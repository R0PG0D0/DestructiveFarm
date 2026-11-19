import re
import time
from datetime import datetime

from flask import jsonify, request

from server import app, auth, database, reloader
from server.awd import competition_phase, db_with_schema, flag_record_ip, now, render_console, round_interval, today_schedule
from server.models import FlagStatus


@app.template_filter('timestamp_to_datetime')
def timestamp_to_datetime(s):
    return datetime.fromtimestamp(s)


@app.route('/')
@auth.auth_required
def index():
    return render_console()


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
