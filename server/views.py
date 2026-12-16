import re
import time
from datetime import datetime

from flask import abort, jsonify, make_response, redirect, render_template, request, send_file, url_for

from server import (
    advisories, agent_check, app, auth, database, fofa_inventory, hunting_cases,
    hunting_repositories, hunting_runs, reloader, tool_settings,
)
from server.awd import competition_phase, db_with_schema, flag_record_ip, now, render_console, round_interval, today_schedule
from server.models import FlagStatus
from server.project_status import get_project_status


def _repository_labels(repository, case):
    advisory = case.get('advisory') or {}
    repository['name'] = advisory.get('title') or repository['id']
    notes = case.get('notes') or {}
    conditions = notes.get('affected_conditions') or ''
    frameworks = (
        '.NET Framework', 'ASP.NET', 'IIS', 'Apache', 'Nginx', 'PHP',
        'Java', 'Spring', 'WordPress',
    )
    repository['target_framework'] = next(
        (framework for framework in frameworks if framework.casefold() in conditions.casefold()),
        '待补充目标框架',
    )
    details, version = hunting_cases.repository_details(repository['id'])
    repository.update(details)
    repository['version'] = version


def _repository_context(query='', cases=()):
    query = str(query or '').strip()[:hunting_repositories.MAX_QUERY_LENGTH]
    try:
        repositories = hunting_repositories.list_repositories(query)
        root = str(hunting_repositories.root_path())
        error = ''
    except hunting_repositories.RepositoryError as exc:
        repositories = []
        root = str(hunting_repositories.root_location())
        error = str(exc)
    case_by_id = {case['id']: case for case in cases}
    for repository in repositories:
        case = case_by_id.get(repository['id']) or {}
        _repository_labels(repository, case)
    return {
        'repo_query': query,
        'repositories': repositories,
        'repository_ids': [repository['id'] for repository in repositories],
        'repository_root': root,
        'repository_error': error,
    }


def _bug_race_page(*, query='', repo_query='', fofa_note='', asset_count='', run=None,
                   error='', repository_command='', repository_command_result=None,
                   repository_command_error='',
                   status=200):
    cases, other_advisories = hunting_cases.list_cases(query)
    repository_context = _repository_context(repo_query, cases)
    cases = [case for case in cases if case['id'] not in repository_context['repository_ids']]
    look_reports = fofa_inventory.list_reports()
    latest_look = fofa_inventory.latest_report()
    response = make_response(render_template(
        'bug_race.html', advisory_query=query, fofa_note=fofa_note, cases=cases,
        other_advisories=other_advisories, limits=hunting_cases.FIELD_LIMITS,
        asset_count=asset_count, run=run, error=error,
        look_reports=look_reports,
        repository_command=repository_command,
        repository_command_result=repository_command_result,
        repository_command_error=repository_command_error,
        latest_look=latest_look,
        **repository_context,
    ), status)
    response.headers['Cache-Control'] = 'no-store'
    return response


@app.template_filter('timestamp_to_datetime')
def timestamp_to_datetime(s):
    return datetime.fromtimestamp(s)


@app.route('/')
@auth.auth_required
def index():
    return render_template('workspaces.html')


@app.route('/awd')
@auth.auth_required
def awd_workspace():
    return render_console()


@app.route('/bug-race', methods=['GET', 'POST'])
@auth.auth_required
def bug_race_workspace():
    if request.method == 'POST':
        origin = request.headers.get('Origin')
        same_origin = origin == request.host_url.rstrip('/') if origin else (
            request.headers.get('Sec-Fetch-Site') == 'same-origin'
        )
        if not same_origin:
            abort(403)
    fields = request.form if request.method == 'POST' else request.args
    query = fields.get('q', '').strip()[:advisories.MAX_QUERY_LENGTH]
    repo_query = fields.get('repo_q', '').strip()[:hunting_repositories.MAX_QUERY_LENGTH]
    fofa_note = request.form.get('fofa_note', '')[:hunting_cases.FIELD_LIMITS['fofa_note']]
    asset_count = fields.get('asset_count', '')
    run = None
    error = ''
    if request.method == 'POST':
        try:
            run = hunting_runs.create(query, fofa_note, asset_count)
        except hunting_runs.InvalidRun:
            error = '请填写有效的 CVE、FOFA 语句和资产条数（1-10000）。'
    return _bug_race_page(
        query=query, repo_query=repo_query, fofa_note=fofa_note,
        asset_count=asset_count, run=run,
        error=error,
    )


@app.route('/bug-race/hunt', methods=['POST'])
@auth.auth_required
def hunting_plan_workspace():
    """Build a local Hunting plan without executing repository code.

    The button is intentionally separate from the legacy task endpoint.  It
    consumes only the selected local Look CSV and the local repository index;
    no CVE script, AWD batch helper, or returned asset is contacted here.
    """
    origin = request.headers.get('Origin')
    same_origin = origin == request.host_url.rstrip('/') if origin else (
        request.headers.get('Sec-Fetch-Site') == 'same-origin'
    )
    if not same_origin:
        abort(403)

    query = request.form.get('q', '').strip()[:advisories.MAX_QUERY_LENGTH]
    repo_query = request.form.get('repo_q', '').strip()[:hunting_repositories.MAX_QUERY_LENGTH]
    selected_look_id = request.form.get('look_id', '').strip()
    cve_id = advisories.canonical_cve(query)
    if not cve_id:
        return _bug_race_page(
            query=query, repo_query=repo_query,
            error='请输入有效的 CVE 编号，并先在下方拉取对应的 CVE 仓库。', status=400,
        )
    try:
        repository = hunting_repositories.get_repository(cve_id)
    except hunting_repositories.RepositoryError:
        app.logger.exception('Could not inspect Hunting repository')
        repository = None
    if repository is None:
        return _bug_race_page(
            query=query, repo_query=repo_query,
            error=f'未找到 {cve_id} 的本地仓库，请先将仓库放入 hunting-repos。', status=400,
        )

    if not selected_look_id:
        return _bug_race_page(
            query=query, repo_query=repo_query, error='请选择 FOFA Excel 资产清单。', status=400,
        )
    look_report, assets = fofa_inventory.load_assets(selected_look_id)
    if look_report is None:
        return _bug_race_page(
            query=query, repo_query=repo_query,
            error='还没有可用的 Look 资产清单，请先完成一次 Look。', status=400,
        )
    try:
        run = hunting_runs.create_plan(cve_id, look_report, repository, assets)
    except hunting_runs.InvalidRun:
        return _bug_race_page(
            query=query, repo_query=repo_query,
            error='无法生成本地只读核查计划，请检查 CVE 仓库和 Look 报告。', status=400,
        )
    return redirect(url_for('hunting_run_workspace', run_id=run['id']), 303)


def _require_same_origin():
    origin = request.headers.get('Origin')
    if origin is not None:
        if origin != request.host_url.rstrip('/'):
            abort(403)
    elif request.headers.get('Sec-Fetch-Site') != 'same-origin':
        abort(403)


@app.route('/bug-race/look', methods=['POST'])
@auth.auth_required
def hunting_look_workspace():
    _require_same_origin()
    fofa_note = request.form.get('fofa_note', '').strip()
    asset_count = request.form.get('asset_count', '')
    try:
        report = fofa_inventory.run(fofa_note, asset_count)
    except fofa_inventory.LookError as exc:
        query = request.form.get('q', '').strip()[:advisories.MAX_QUERY_LENGTH]
        repo_query = request.form.get('repo_q', '').strip()[:hunting_repositories.MAX_QUERY_LENGTH]
        return _bug_race_page(
            query=query, repo_query=repo_query, fofa_note=fofa_note,
            asset_count=asset_count, error=str(exc), status=400,
        )
    except Exception:
        app.logger.exception('Could not create FOFA Look report')
        query = request.form.get('q', '').strip()[:advisories.MAX_QUERY_LENGTH]
        repo_query = request.form.get('repo_q', '').strip()[:hunting_repositories.MAX_QUERY_LENGTH]
        return _bug_race_page(
            query=query, repo_query=repo_query, fofa_note=fofa_note,
            asset_count=asset_count, error='生成 Look 报告失败，请查看服务日志。', status=500,
        )
    return redirect(url_for('hunting_look_result', look_id=report['id']), 303)


@app.route('/bug-race/repos/command', methods=['POST'])
@auth.auth_required
def hunting_repository_command():
    origin = request.headers.get('Origin')
    same_origin = origin == request.host_url.rstrip('/') if origin else (
        request.headers.get('Sec-Fetch-Site') == 'same-origin'
    )
    if not same_origin:
        abort(403)
    command = request.form.get('repository_command', '')
    try:
        result = hunting_repositories.run_command(command)
    except hunting_repositories.RepositoryError as exc:
        return _bug_race_page(
            repository_command=command, repository_command_error=str(exc), status=400,
        )
    return _bug_race_page(
        repository_command='', repository_command_result=result,
    )


@app.route('/bug-race/repos/<repo_id>')
@auth.auth_required
def hunting_repository_workspace(repo_id):
    repository = hunting_repositories.get_repository(repo_id)
    if repository is None:
        abort(404)
    response = make_response(render_template('hunting_repository.html', repository=repository))
    response.headers['Cache-Control'] = 'no-store'
    return response


def _repository_editor(repo_id, fields, version, *, relative_path=None, error='', status=200):
    response = make_response(render_template(
        'hunting_edit.html', repo_id=repo_id, fields=fields, version=version,
        relative_path=relative_path, error=error,
    ), status)
    response.headers['Cache-Control'] = 'no-store'
    response.headers['X-Frame-Options'] = 'DENY'
    return response


@app.route('/bug-race/repos/<repo_id>/edit', methods=['GET', 'POST'])
@auth.auth_required
def edit_hunting_repository(repo_id):
    repository = hunting_repositories.get_repository(repo_id)
    if repository is None:
        abort(404)
    if request.method == 'GET':
        advisory = next(iter(advisories.search(repo_id)), None)
        _repository_labels(repository, hunting_cases.get_case(repo_id, advisory))
        return _repository_editor(repo_id, repository, repository['version'])

    _require_same_origin()
    fields = {key: request.form.get(key, '').strip() for key in ('name', 'target_framework')}
    version = request.form.get('version', '')
    try:
        if not fields['name'] or len(fields['name']) > 256 or len(fields['target_framework']) > 4096:
            return _repository_editor(repo_id, fields, version, error='请填写漏洞名称并检查字段长度。', status=400)
        hunting_cases.save_repository_details(repo_id, fields, version)
    except hunting_cases.NotesChanged:
        return _repository_editor(repo_id, fields, version, error='记录已更新，请重新打开后合并。', status=409)
    except OSError:
        return _repository_editor(repo_id, fields, version, error='无法写入本地记录。', status=500)
    return redirect(url_for('bug_race_workspace'), 303)


@app.route('/bug-race/repos/<repo_id>/edit/<path:relative_path>', methods=['GET', 'POST'])
@auth.auth_required
def edit_hunting_document(repo_id, relative_path):
    if request.method == 'POST':
        _require_same_origin()
    try:
        document = hunting_repositories.read_document(repo_id, relative_path)
    except OSError:
        abort(404)
    if document is None:
        abort(404)
    if request.method == 'GET':
        return _repository_editor(repo_id, document, document['version'], relative_path=relative_path)

    version = request.form.get('version', '')
    content = request.form['content']
    try:
        hunting_repositories.save_document(repo_id, relative_path, content, version)
    except hunting_repositories.DocumentChanged as exc:
        error, status = str(exc), 409
    except hunting_repositories.RepositoryError as exc:
        error, status = str(exc), 400
    except OSError:
        error, status = '无法保存文档，请检查文件权限。', 500
    else:
        return redirect(url_for('hunting_repository_file', repo_id=repo_id, relative_path=relative_path), 303)
    return _repository_editor(repo_id, {'content': content}, version, relative_path=relative_path,
                              error=error, status=status)


@app.route('/bug-race/repos/<repo_id>/file/<path:relative_path>')
@auth.auth_required
def hunting_repository_file(repo_id, relative_path):
    repository = hunting_repositories.get_repository(repo_id)
    file_data = hunting_repositories.read_text(repo_id, relative_path)
    if repository is None or file_data is None:
        abort(404)
    response = make_response(render_template(
        'hunting_repository_file.html', repository=repository, file_data=file_data,
    ))
    response.headers['Cache-Control'] = 'no-store'
    return response


@app.route('/bug-race/repos/<repo_id>/download/<path:relative_path>')
@auth.auth_required
def hunting_repository_download(repo_id, relative_path):
    path = hunting_repositories.file_path(repo_id, relative_path)
    if path is None:
        abort(404)
    return send_file(path, as_attachment=True, download_name=path.name)


@app.route('/bug-race/looks/<look_id>')
@auth.auth_required
def hunting_look_result(look_id):
    report = fofa_inventory.read(look_id)
    if report is None:
        abort(404)
    response = make_response(render_template('hunting_look.html', report=report))
    response.headers['Cache-Control'] = 'no-store'
    return response


@app.route('/bug-race/looks/<look_id>/files/<filename>')
@auth.auth_required
def hunting_look_file(look_id, filename):
    path = fofa_inventory.file_path(look_id, filename)
    if path is None:
        abort(404)
    return send_file(path, as_attachment=True, download_name=filename)


@app.route('/bug-race/look/download')
@auth.auth_required
def hunting_latest_look_file():
    path = fofa_inventory.latest_file_path('fofa_assets.xlsx')
    if path is None:
        abort(404)
    return send_file(path, as_attachment=True, download_name='fofa_assets.xlsx')


@app.route('/bug-race/runs/<run_id>')
@auth.auth_required
def hunting_run_workspace(run_id):
    run = hunting_runs.read(run_id)
    if run is None:
        abort(404)
    response = make_response(render_template('hunting_run.html', run=run))
    response.headers['Cache-Control'] = 'no-store'
    return response


def _cve_page(case, *, message='', error='', status=200):
    response = make_response(render_template(
        'hunting_cve.html', case=case, message=message, error=error,
        limits=hunting_cases.FIELD_LIMITS,
    ), status)
    response.headers['Cache-Control'] = 'no-store'
    return response


@app.route('/bug-race/cves/<cve_id>', methods=['GET', 'POST'])
@auth.auth_required
def hunting_cve_workspace(cve_id):
    canonical = hunting_cases.folder_id(cve_id)
    if not canonical:
        abort(404)
    if canonical != cve_id and request.method == 'GET':
        return redirect(url_for('hunting_cve_workspace', cve_id=canonical))
    advisory = next(iter(advisories.search(canonical)), None)
    case = hunting_cases.get_case(canonical, advisory)
    if request.method == 'POST':
        case['notes']['fofa_note'] = request.form.get('fofa_note', '')[:hunting_cases.FIELD_LIMITS['fofa_note']]
    message = '核查记录已保存。' if request.args.get('saved') == '1' else ''
    return _cve_page(case, message=message)


@app.route('/bug-race/cves/<cve_id>/notes', methods=['POST'])
@auth.auth_required
def save_hunting_cve_notes(cve_id):
    if hunting_cases.folder_id(cve_id) != cve_id:
        abort(404)
    origin = request.headers.get('Origin')
    if origin is None:
        same_origin = request.headers.get('Sec-Fetch-Site') == 'same-origin'
    else:
        same_origin = origin == request.host_url.rstrip('/')
    if not same_origin:
        abort(403)

    notes = {field: request.form.get(field, '') for field in hunting_cases.FIELD_LIMITS}
    version = request.form.get('version', '')
    advisory = next(iter(advisories.search(cve_id)), None)
    case = {'id': cve_id, 'advisory': advisory, 'notes': notes, 'version': version}
    if any(len(notes[field]) > limit for field, limit in hunting_cases.FIELD_LIMITS.items()):
        return _cve_page(case, error='有字段超出了长度限制，请缩短内容后保存。', status=400)
    try:
        hunting_cases.save_notes(cve_id, notes, version)
    except hunting_cases.NotesChanged:
        return _cve_page(case, error='记录已在其他页面更新，请重新打开记录后合并。', status=409)
    except OSError:
        app.logger.exception('Could not save CVE notes for %s', cve_id)
        return _cve_page(case, error='无法写入本地记录，请稍后重试。', status=500)
    return redirect(url_for('hunting_cve_workspace', cve_id=cve_id, saved=1), 303)


@app.route('/bug-race/advisories/import', methods=['POST'])
@auth.auth_required
def hunting_advisory_import():
    if request.headers.get('Sec-Fetch-Site') == 'cross-site':
        abort(403)
    repository = request.form.get('repository', '')
    query = request.form.get('q', '')[:advisories.MAX_QUERY_LENGTH]
    if not advisories.start_import(repository):
        return jsonify(error='请填写 GitHub Advisory Database 的官方仓库地址。'), 400
    return redirect(url_for('bug_race_workspace', q=query), 303)


@app.route('/bug-race/advisories/status')
@auth.auth_required
def hunting_advisory_status():
    response = jsonify(advisories.import_status())
    response.headers['Cache-Control'] = 'no-store'
    return response


@app.route('/settings', methods=['GET', 'POST'])
@auth.auth_required
def settings_workspace():
    error = None
    status = 200
    if request.method == 'POST':
        _require_same_origin()
        try:
            tool_settings.save(request.form)
        except (ValueError, agent_check.AgentCheckError) as exc:
            error, status = str(exc), 400
        except tool_settings.StorageError as exc:
            error, status = str(exc), 500
        else:
            return redirect(url_for('settings_workspace', saved=1), 303)

    try:
        settings = tool_settings.load()
    except tool_settings.StorageError as exc:
        settings = None
        error, status = str(exc), 500
    response = make_response(render_template(
        'settings.html', error=error, saved=request.method == 'GET' and request.args.get('saved') == '1',
        provider_urls=agent_check.provider_urls(), fofa_url=fofa_inventory.FOFA_API_URL,
        base_url=settings.base_url if settings else '', model=settings.model if settings else '',
        agent_saved=bool(settings and settings.agent_key),
        fofa_saved=bool(settings and settings.fofa_key),
        fofa_configured=bool(settings and settings.effective_fofa_key),
    ), status)
    response.headers['Cache-Control'] = 'no-store'
    response.headers['X-Frame-Options'] = 'DENY'
    return response


@app.route('/settings/test/<tool>', methods=['POST'])
@auth.auth_required
def test_tool_connection(tool):
    _require_same_origin()
    if tool not in ('agent', 'fofa'):
        abort(404)
    start = time.monotonic()
    try:
        form = request.form
        if form.get(f'clear_{tool}_key'):
            raise ValueError('请先取消勾选清除 Key，再测试连接。')
        settings = tool_settings.load()
        if tool == 'agent':
            base_url = form.get('base_url', settings.base_url).strip().rstrip('/')
            model = form.get('model', settings.model).strip()
            key = tool_settings.submitted_key(form, 'agent_key', 'Agent') or settings.agent_key_for(base_url)
            if not key:
                raise ValueError('请填写 Agent API Key。')
            agent_check.request_project_status_tool(base_url, key, model, agent_check.provider_urls())
            message = '模型工具调用验证成功'
            if form.get('save_agent') == '1':
                tool_settings.save({'base_url': base_url, 'model': model, 'agent_key': key},
                                   expected_agent=settings)
                message = '验证成功，已保存'
        else:
            key = tool_settings.submitted_key(form, 'fofa_key', 'FOFA') or settings.effective_fofa_key
            if not key:
                raise ValueError('请填写 FOFA API Key。')
            fofa_inventory.check_account(key)
            message = 'FOFA 账号验证成功'
    except (ValueError, tool_settings.StorageError, agent_check.AgentCheckError, fofa_inventory.ApiError) as exc:
        response = jsonify(ok=False, message=str(exc))
        response.status_code = 400
    else:
        response = jsonify(ok=True, message=message, elapsed_ms=round((time.monotonic() - start) * 1000))
    response.headers['Cache-Control'] = 'no-store'
    return response


@app.route('/agent-check', methods=['GET', 'POST'])
@auth.auth_required
def agent_check_workspace():
    if request.method == 'POST':
        _require_same_origin()
    error = None
    result = None
    try:
        settings = tool_settings.load()
    except tool_settings.StorageError as exc:
        settings = tool_settings.Settings()
        error = str(exc)
    base_url = request.form.get('base_url', settings.base_url).strip().rstrip('/')
    model = request.form.get('model', settings.model).strip()
    if request.method == 'POST':
        try:
            key = request.form.get('api_key', '').strip() or settings.agent_key_for(base_url)
            if key:
                agent_check.request_project_status_tool(base_url, key, model, agent_check.provider_urls())
                result = get_project_status()
                error = None
            elif not error:
                error = '请先在设置中保存 Agent API Key，或填写临时 Key。'
        except agent_check.AgentCheckError as exc:
            error = str(exc)

    response = make_response(render_template(
        'agent_check.html', base_url=base_url, model=model, error=error, result=result,
        agent_saved=bool(settings.agent_key),
    ))
    response.headers['Cache-Control'] = 'no-store'
    response.headers['X-Frame-Options'] = 'DENY'
    return response


FORM_DATETIME_FORMAT = '%Y-%m-%d %H:%M'
FLAGS_PER_PAGE = 30


@app.route('/ui/show_flags', methods=['POST'])
@auth.auth_required
def show_flags():
    conditions = []
    mode = request.form.get('round_mode', '')
    flag_scope = None
    if mode:
        db = db_with_schema()
        if mode == 'auto':
            schedule = today_schedule(db)
            phase = competition_phase(schedule, now())
            round_no = phase['current_round']
            if schedule is not None and round_no is None:
                round_no = schedule['total_rounds'] if phase['competition_status'] == 'ended' else 1
        elif mode == 'manual':
            try:
                schedule_id = int(request.form.get('round_id', ''))
                round_no = int(request.form.get('round_no', ''))
                if not 1 <= schedule_id <= 2**63 - 1:
                    raise ValueError
            except ValueError:
                return jsonify(error='轮次无效'), 400
            schedule = db.execute('SELECT * FROM awd_rounds WHERE id = ?', (schedule_id,)).fetchone()
            if schedule is None or not 1 <= round_no <= schedule['total_rounds']:
                return jsonify(error='轮次无效'), 400
        else:
            return jsonify(error='查询模式无效'), 400
        flag_scope = {'mode': mode, 'round_no': round_no}
        if schedule is not None:
            start, end = round_interval(schedule, round_no)
            conditions.extend([('time >= ?', start), ('time < ?', end)])
            flag_scope.update(schedule_id=schedule['id'], start_time=start, end_time=end)

    for column in ['sploit', 'status', 'team']:
        value = request.form.get(column, '')
        if value:
            conditions.append(('{} = ?'.format(column), value))
    for column in ['flag', 'checksystem_response']:
        value = request.form.get(column, '')
        if value:
            conditions.append(('INSTR(LOWER({}), ?)'.format(column), value.lower()))
    for param in ['time-since', 'time-until']:
        value = request.form.get(param, '').strip()
        if value:
            timestamp = round(datetime.strptime(value, FORM_DATETIME_FORMAT).timestamp())
            sign = '>=' if param == 'time-since' else '<='
            conditions.append(('time {} ?'.format(sign), timestamp))
    page_number = int(request.form.get('page-number', '1'))
    if page_number < 1:
        raise ValueError('Invalid page-number')

    if conditions:
        chunks, values = list(zip(*conditions))
        conditions_sql = 'WHERE ' + ' AND '.join(chunks)
        conditions_args = list(values)
    else:
        conditions_sql = ''
        conditions_args = []

    sql = 'SELECT * FROM flags ' + conditions_sql + ' ORDER BY time DESC LIMIT ? OFFSET ?'
    args = conditions_args + [FLAGS_PER_PAGE, FLAGS_PER_PAGE * (page_number - 1)]
    flags = database.query(sql, args)

    sql = 'SELECT COUNT(*) FROM flags ' + conditions_sql
    args = conditions_args
    total_count = database.query(sql, args)[0][0]

    teams = reloader.get_config().get('TEAMS') or {}
    return jsonify({
        'rows': [dict(item, ip=flag_record_ip(item['team'], teams)) for item in flags],

        'rows_per_page': FLAGS_PER_PAGE,
        'total_count': total_count,
        'flag_scope': flag_scope,
    })


@app.route('/ui/post_flags_manual', methods=['POST'])
@auth.auth_required
def post_flags_manual():
    config = reloader.get_config()
    flags = re.findall(config['FLAG_FORMAT'], request.form['text'])

    cur_time = round(time.time())
    rows = [(item, 'Manual', '*', cur_time, FlagStatus.QUEUED.name)
            for item in flags]

    db = database.get()
    db.executemany("INSERT OR IGNORE INTO flags (flag, sploit, team, time, status) "
                   "VALUES (?, ?, ?, ?, ?)", rows)
    db.commit()

    return ''
