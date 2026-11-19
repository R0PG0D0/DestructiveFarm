var flagTimestamp = new Intl.DateTimeFormat('sv-SE', {
    timeZone: 'Asia/Shanghai', year: 'numeric', month: '2-digit', day: '2-digit',
    hour: '2-digit', minute: '2-digit', second: '2-digit', hourCycle: 'h23'
});

function escapeHtml(text) {
    return $('<div>').text(text).html();
}

function terminalAttribute(text) {
    return escapeHtml(text === null || text === undefined ? '' : text).replace(/"/g, '&quot;').replace(/'/g, '&#39;');
}

function statusLabel(status) {
    var labels = {QUEUED: '排队中', ACCEPTED: 'own', REJECTED: 'reject', SKIPPED: '已跳过'};
    return Object.prototype.hasOwnProperty.call(labels, status) ? labels[status] : status;
}

function generateFlagTableRows(rows) {
    var html = '';
    rows.forEach(function (item) {
        var cells = [
            item.sploit === 'Manual' ? '手动提交' : item.sploit,
            item.ip || '—',
            item.flag,
            flagTimestamp.format(item.time * 1000),
            statusLabel(item.status)
        ];

        html += '<tr>';
        cells.forEach(function (text, index) {
            var classes = {2: 'cell-flag', 3: 'cell-time'};
            if (index === 4) {
                var style = {ACCEPTED: 'accepted', REJECTED: 'rejected', QUEUED: 'queued', SKIPPED: 'skipped'};
                var token = Object.prototype.hasOwnProperty.call(style, item.status) ? style[item.status] : 'unknown';
                html += '<td><span class="status-badge status-' + token + '">' + escapeHtml(text) + '</span></td>';
            } else {
                html += '<td class="' + (classes[index] || '') + '">' + escapeHtml(text) + '</td>';
            }
        });
        var terminalIcon = '<svg class="ui-icon" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.7" aria-hidden="true"><path d="m5 7 5 5-5 5M13 17h6"/></svg>';
        html += '<td><div class="flag-terminal-actions">' +
            '<button type="button" class="btn btn-sm terminal-btn terminal-btn-exp" aria-controls="terminal-panel"' +
            ' data-team="' + terminalAttribute(item.team) + '"' +
            ' data-flag="' + terminalAttribute(item.flag) + '"' +
            ' data-response="' + terminalAttribute(item.checksystem_response) + '">' + terminalIcon + 'EXP 终端</button>' +
            '<button type="button" class="btn btn-sm terminal-btn terminal-btn-horse" aria-controls="terminal-panel"' +
            ' data-team="' + terminalAttribute(item.team) + '"' +
            ' data-flag="' + terminalAttribute(item.flag) + '"' +
            ' data-response="' + terminalAttribute(item.checksystem_response) + '">' +
            terminalIcon + 'Horse 终端</button></div></td>';
        html += '</tr>';
    });
    return html || '<tr class="empty-state"><td colspan="6"><span class="empty-icon"><svg class="ui-icon" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.5" aria-hidden="true"><path d="M4 5h16v15H4zM8 2v6m8-6v6M8 12h8m-8 4h5"/></svg></span><strong>暂无符合条件的 Flag</strong><p>可以调整筛选条件，或等待脚本结果入库。</p></td></tr>';
}

function generatePaginator(totalCount, rowsPerPage, pageNumber) {
    var totalPages = Math.ceil(totalCount / rowsPerPage);
    if (totalPages <= 1) return '';
    var firstShown = Math.max(1, pageNumber - 3);
    var lastShown = Math.min(totalPages, pageNumber + 3);

    var html = '';
    if (firstShown > 1)
        html += '<li class="page-item"><a class="page-link" href="#" data-content="1" title="首页" aria-label="首页">«</a></li>';

    for (var i = firstShown; i <= lastShown; i++) {
        var extraClasses = (i === pageNumber ? "active" : "");
        var current = i === pageNumber ? ' aria-current="page"' : '';
        html += '<li class="page-item ' + extraClasses + '">' +
            '<a class="page-link" href="#" data-content="' + i + '" aria-label="第 ' + i + ' 页"' + current + '>' + i + '</a>' +
        '</li>';
    }

    if (lastShown < totalPages)
        html += '<li class="page-item">' +
            '<a class="page-link" href="#" data-content="' + totalPages + '" title="末页" aria-label="末页">»</a>' +
        '</li>';
    return html;
}

function getPageNumber() {
    return parseInt($('#page-number').val());
}

function setPageNumber(number) {
    $('#page-number').val(number);
}

var flagRequest = null;
var flagRequestId = 0;
var flagRoundKey = '';
var flagRoundFields = null;
var flagPageSize = 0;
var flagServerPageSize = 0;
var flagPageScope = '';
var flagClock = new Intl.DateTimeFormat('zh-CN', {
    timeZone: 'Asia/Shanghai', hour: '2-digit', minute: '2-digit', second: '2-digit', hourCycle: 'h23'
});

function setFlagRoundQuery(schedule, roundNo, followCurrent) {
    flagRoundFields = followCurrent || !schedule ? {round_mode: 'auto'} :
        {round_mode: 'manual', round_id: schedule.id, round_no: roundNo};
    var key = JSON.stringify([flagRoundFields, roundNo, schedule && schedule.id,
        schedule && schedule.start_time, schedule && schedule.end_time, schedule && schedule.total_rounds]);
    if (key === flagRoundKey) return;
    flagRoundKey = key;
    setPageNumber(1);
    $('#terminal-panel').hide();
    $('#terminal-output').text('');
    showFlags();
}

function measureFlagPage(results, rows) {
    if (!rows.length) return {fits: 0, withPager: 0};
    var card = results[0];
    var table = results.find('.results-table-scroll')[0];
    var body = table.querySelector('tbody');
    $('.query-status').hide();
    results.css('visibility', 'hidden').show();
    try {
        body.innerHTML = generateFlagTableRows(rows);
        var scrollY = window.scrollY;
        var bottom = document.documentElement.clientHeight - (table.offsetHeight - table.clientHeight) - 2;
        if (body.rows[0].getBoundingClientRect().bottom + scrollY > bottom) {
            // A tall query panel can push the card below the fold; size for a viewport starting at the card.
            bottom += card.getBoundingClientRect().top + scrollY;
        }
        var fits = 0;
        var withPager = 0;
        var pagerHeight = 61; // A 29px link and 16px padding on each side.
        for (var i = 0; i < body.rows.length; i++) {
            var rowBottom = body.rows[i].getBoundingClientRect().bottom + scrollY;
            if (rowBottom > bottom) break;
            fits++;
            if (rowBottom <= bottom - pagerHeight) withPager++;
        }
        return {fits: fits, withPager: withPager};
    } finally {
        results.hide().css('visibility', '');
        $('.query-status').show();
    }
}

function flagScopeKey(response) {
    var scope = response.flag_scope || {};
    return JSON.stringify([scope.schedule_id, scope.round_no, scope.start_time, scope.end_time]);
}

function renderFlagScope(scope) {
    if (scope && scope.round_no) {
        $('#flag-round-context').text('第 ' + scope.round_no + ' 轮 · ' +
            flagClock.format(scope.start_time * 1000) + '–' +
            flagClock.format(scope.end_time * 1000) + '（北京时间） · ');
    } else {
        $('#flag-round-context').text(scope ? '未设置比赛时间 · ' : '');
    }
}

async function showFlags() {
    var id = ++flagRequestId;
    if (flagRequest) flagRequest.abort();
    var page = flagPageSize && getPageNumber() || 1;
    var fields = $('#show-flags-form').serializeArray().filter(function (field) { return field.name !== 'page-number'; });
    var roundFields = flagRoundFields || ($('#flag-round-context').length ? {round_mode: 'auto'} : {});
    $.each(roundFields, function (name, value) { fields.push({name: name, value: value}); });

    var results = $('.search-results').hide();
    results.find('.results-heading .pagination').remove();
    var pager = results.children('.pagination').empty().attr('aria-label', '结果分页');
    var loading = $('.query-status').text('正在加载……').show();
    function requestFlagPage(number) {
        var params = fields.concat({name: 'page-number', value: number});
        flagRequest = $.post('/ui/show_flags', $.param(params));
        return flagRequest;
    }

    try {
        var offset = (page - 1) * flagPageSize;
        var sourcePage = page === 1 ? 1 : Math.floor(offset / flagServerPageSize) + 1;
        var response = await requestFlagPage(sourcePage);
        if (id !== flagRequestId) return;
        var scopeKey = flagScopeKey(response);
        if (page > 1 && (offset >= response.total_count || scopeKey !== flagPageScope)) {
            setPageNumber(1);
            return showFlags();
        }
        renderFlagScope(response.flag_scope);
        results.find('.total-count').text(response.total_count);
        var rows = response.rows.slice(page === 1 ? 0 : offset % flagServerPageSize);
        if (page === 1) {
            flagServerPageSize = response.rows_per_page;
            var dimensions = measureFlagPage(results, rows);
            while (rows.length && dimensions.fits === rows.length && rows.length < response.total_count) {
                var sample = await requestFlagPage(++sourcePage);
                if (id !== flagRequestId) return;
                if (flagScopeKey(sample) !== scopeKey) return showFlags();
                if (!sample.rows.length) break;
                rows = rows.concat(sample.rows);
                dimensions = measureFlagPage(results, rows);
            }
            flagPageSize = Math.max(1, response.total_count <= dimensions.fits ? dimensions.fits : dimensions.withPager);
            flagPageScope = scopeKey;
        } else {
            var wanted = Math.min(flagPageSize, response.total_count - offset);
            while (rows.length < wanted) {
                var next = await requestFlagPage(++sourcePage);
                if (id !== flagRequestId) return;
                if (flagScopeKey(next) !== scopeKey) {
                    setPageNumber(1);
                    return showFlags();
                }
                if (!next.rows.length) break;
                rows = rows.concat(next.rows);
            }
        }
        results.find('tbody').html(generateFlagTableRows(rows.slice(0, flagPageSize)));
        pager.html(generatePaginator(response.total_count, flagPageSize, page));
        pager.find('.page-link').click(function (event) {
            event.preventDefault();
            var chosen = $(this).data('content');
            if (chosen === page) return;
            setPageNumber(chosen);
            showFlags();
        });
        $('.flag-terminal-actions .terminal-btn').click(showFlagTerminal);
        loading.hide();
        results.show();
    } catch (error) {
        if (id === flagRequestId) loading.text('加载 Flag 失败，请检查网络或服务状态。').show();
    } finally {
        if (id === flagRequestId) flagRequest = null;
    }
}

function showFlagTerminal() {
    var button = $(this);
    if (button.hasClass('terminal-btn-exp')) {
        openExpShell(button);
        return;
    }
    if (button.hasClass('terminal-btn-horse')) {
        openHorseShell(button);
        return;
    }
    detachTerminal();
    $('#terminal-panel strong').text(button.hasClass('terminal-btn-horse') ? 'Horse 终端' : '终端查看器');
    $('#inline-terminal-form').hide();
    $('#terminal-output').removeClass('terminal-live').text('暂无 Horse 终端记录。');
    $('#terminal-panel').show();
}

var terminalSession = {id: null, offset: 0, timer: null, ip: '', port: 0, mode: 'exp'};

function terminalStripAnsi(text) {
    return text.replace(/\x1b\[[0-9;?]*[ -/]*[@-~]/g, '');
}

function terminalDecode(data) {
    var raw = window.atob(data || '');
    var bytes = new Uint8Array(raw.length);
    for (var i = 0; i < raw.length; i++) bytes[i] = raw.charCodeAt(i);
    return new TextDecoder().decode(bytes);
}

function terminalAppend(text) {
    if (!text) return;
    var output = $('#terminal-output');
    var node = output[0];
    var atBottom = node.scrollTop + node.clientHeight >= node.scrollHeight - 40;
    output.append(document.createTextNode(terminalStripAnsi(text)));
    if (atBottom) node.scrollTop = node.scrollHeight;
}

function terminalSend(data) {
    if (!terminalSession.id) return;
    $.ajax({
        url: '/api/awd/shells/' + encodeURIComponent(terminalSession.id) + '/input',
        method: 'POST', contentType: 'application/json', data: JSON.stringify({data: data})
    });
}

function terminalPoll() {
    var id = terminalSession.id;
    if (!id) return;
    clearTimeout(terminalSession.timer);
    $.getJSON('/api/awd/shells/' + encodeURIComponent(id) +
            '/output?offset=' + encodeURIComponent(terminalSession.offset))
        .done(function (data) {
            if (terminalSession.id !== id) return;
            terminalAppend(terminalDecode(data.data));
            terminalSession.offset = data.next;
            if (data.eof) {
                terminalAppend('\n[会话已结束]\n');
                terminalSession.id = null;
                return;
            }
            terminalSession.timer = setTimeout(terminalPoll, 250);
        })
        .fail(function (xhr) {
            if (terminalSession.id !== id) return;
            if (xhr.status === 404) {
                terminalAppend('\n[会话不存在，请重新点击 EXP 终端]\n');
                terminalSession.id = null;
                return;
            }
            terminalSession.timer = setTimeout(terminalPoll, 1000);
        });
}

function ensureTerminalInput() {
    if ($('#inline-terminal-form').length) return;
    var form = $(
        '<form id="inline-terminal-form" class="inline-terminal-form">' +
        '<input id="inline-terminal-input" type="text" autocomplete="off" ' +
        'autocapitalize="off" spellcheck="false" placeholder="输入命令后回车，例如 cat /home/flag">' +
        '<button type="submit">发送</button>' +
        '<button type="button" id="inline-terminal-ctrl-c">Ctrl+C</button>' +
        '</form>'
    );
    form.on('submit', function (event) {
        event.preventDefault();
        var value = $('#inline-terminal-input').val();
        if (!value) return;
        if (terminalSession.mode === 'horse') horseExec(value);
        else {
            $('#inline-terminal-input').val('');
            terminalSend(value + '\n');
        }
    });
    form.find('#inline-terminal-ctrl-c').on('click', function () {
        if (terminalSession.mode !== 'horse') terminalSend('\u0003');
        $('#inline-terminal-input').focus();
    });
    $('#terminal-panel').append(form);
}

function detachTerminal() {
    clearTimeout(terminalSession.timer);
    terminalSession.timer = null;
    $('#terminal-panel').hide();
}

function attachTerminal(session, ip, port) {
    ensureTerminalInput();
    if (terminalSession.id !== session.id) {
        clearTimeout(terminalSession.timer);
        terminalSession = {id: session.id, offset: 0, timer: null, ip: ip, port: port};
        $('#terminal-output').text('');
    } else {
        terminalSession.ip = ip;
        terminalSession.port = port;
    }
    clearTimeout(terminalSession.timer);
    $('#terminal-panel strong').text('EXP 终端 · ' + ip + ':' + port);
    $('#terminal-output').addClass('terminal-live').show();
    $('#inline-terminal-form').show();
    $('#terminal-panel').show();
    $('#inline-terminal-input').focus();
    terminalPoll();
}

function openHorseShell(button) {
    var ip = String(button.data('team') || '');
    var response = String(button.data('response') || '');
    var match = response.match(/:(\d{1,5})$/);
    var port = match ? Number(match[1]) : 0;
    ensureTerminalInput();
    clearTimeout(terminalSession.timer);
    terminalSession = {id: null, offset: 0, timer: null, ip: ip, port: port, mode: 'horse'};
    $('#terminal-panel strong').text('Horse 终端' + (ip && port ? ' · ' + ip + ':' + port : ''));
    $('#inline-terminal-form').show();
    $('#inline-terminal-input').val('').attr('placeholder', '输入命令，经 rcm.php 执行').focus();
    $('#terminal-output').addClass('terminal-live').text('正在连接 Horse 终端…\n');
    $('#terminal-panel').show();
    if (!ip || !port) {
        terminalAppend('这条记录没有目标端口，无法建立 Horse 终端。\n');
        return;
    }
    var payload = selectedRoundPayload();
    payload.ip = ip;
    payload.port = port;
    $.ajax({
        url: '/api/awd/shells', method: 'POST', dataType: 'json',
        contentType: 'application/json', data: JSON.stringify(payload)
    }).done(function (session) {
        terminalSession.id = session.id;
        terminalAppend('Horse 终端已就绪（rcm.php）\n');
    }).fail(function (xhr) {
        var message = (xhr.responseJSON && xhr.responseJSON.error) || '无法建立持久会话';
        terminalAppend('[Horse 错误] ' + message + '\n');
    });
}

function horseExec(command) {
    if (terminalSession.mode !== 'horse' || !terminalSession.ip) return;
    var input = $('#inline-terminal-input');
    input.val('').prop('disabled', true);
    terminalAppend('horse$ ' + command + '\n');
    $.ajax({
        url: '/api/awd/horses/exec', method: 'POST', dataType: 'json',
        contentType: 'application/json',
        data: JSON.stringify({ip: terminalSession.ip, port: terminalSession.port, command: command})
    }).done(function (data) {
        terminalAppend((data.output || '(无输出)') + '\n');
    }).fail(function (xhr) {
        var message = (xhr.responseJSON && xhr.responseJSON.error) || '执行失败';
        terminalAppend('[Horse 错误] ' + message + '\n');
    }).always(function () {
        input.prop('disabled', false).focus();
    });
}

function openExpShell(button) {
    var ip = String(button.data('team') || '');
    var response = String(button.data('response') || '');
    var match = response.match(/:(\d{1,5})$/);
    var port = match ? Number(match[1]) : 0;
    if (terminalSession.mode !== 'exp') {
        clearTimeout(terminalSession.timer);
        terminalSession.timer = null;
        terminalSession.offset = 0;
        terminalSession.id = null;
        terminalSession.mode = 'exp';
        $('#terminal-output').text('');
    }
    $('#inline-terminal-input').attr('placeholder', '输入命令后回车，例如 cat /home/flag');
    $('#terminal-panel').show();
    $('#terminal-panel strong').text('EXP 终端' + (ip ? ' · ' + ip : ''));
    $('#inline-terminal-form').hide();
    if (!ip || !port) {
        $('#terminal-output').removeClass('terminal-live').text([
            '目标：' + (ip || '未知'),
            'Flag: ' + (button.data('flag') || ''),
            '评分系统响应：' + response,
            '',
            '这条记录没有目标端口，无法建立交互终端。'
        ].join('\n'));
        return;
    }
    var sameTarget = terminalSession.id && terminalSession.ip === ip && terminalSession.port === port;
    if (!sameTarget) {
        $('#terminal-output').removeClass('terminal-live').text('正在连接持久终端…');
    }
    var payload = selectedRoundPayload();
    payload.ip = ip;
    payload.port = port;
    $.ajax({
        url: '/api/awd/shells', method: 'POST', dataType: 'json',
        contentType: 'application/json', data: JSON.stringify(payload)
    }).done(function (session) {
        attachTerminal(session, ip, port);
    }).fail(function (xhr) {
        var message = (xhr.responseJSON && xhr.responseJSON.error) || '无法启动交互终端';
        if (xhr.status === 404) {
            message = '当前后端进程还没有加载持久终端接口，请重启 RoundBreaker 服务后重试';
        }
        $('#terminal-panel strong').text('EXP 终端');
        $('#terminal-output').removeClass('terminal-live').text('终端启动失败：' + message);
    });
}


var burstRunning = false;

function showFlagDialog(title, description) {
    var dialog = document.getElementById('flag-action-dialog');
    $('#flag-action-title').text(title);
    $('#flag-action-description').text(description);
    if (dialog && !dialog.open) dialog.showModal();
}

function farmToast(message, error) {
    var toast = $('#awd-toast');
    if (!toast.length) return;
    toast.text(message).stop(true, true).fadeIn(120).delay(3200).fadeOut(250)
        .css('background', error ? '#7d2b2b' : '');
}

function farmProgress(message) {
    var toast = $('#awd-toast');
    if (!toast.length) return;
    // Progress stays visible until the job finishes; restarting the fade
    // animation on every poll caused the toast to flicker.
    toast.stop(true, true).text(message).css('background', '').show();
}

function manualTargets() {
    try {
        var saved = JSON.parse(window.localStorage.getItem('roundbreaker.manual-endpoints.v1') || '[]');
        if (!Array.isArray(saved)) return [];
        return saved.filter(function (item) {
            return item && typeof item.ip === 'string' && Number.isInteger(Number(item.port)) &&
                Number(item.port) >= 1 && Number(item.port) <= 65535;
        }).map(function (item) { return {ip: item.ip, port: Number(item.port)}; });
    } catch (error) {
        return [];
    }
}

function selectedRoundPayload() {
    var fields = flagRoundFields || {};
    if (fields.round_mode === 'manual' && Number(fields.round_id) > 0) {
        return {round_id: Number(fields.round_id), round_no: Number(fields.round_no)};
    }
    return {round_id: 0, round_no: 0};
}

var targetStatusKey = 'roundbreaker.target-status.v1';

function recordBurstResults(results, shellKeys) {
    var statuses;
    try {
        statuses = JSON.parse(window.localStorage.getItem(targetStatusKey) || '{}');
    } catch (error) {
        statuses = {};
    }
    if (!statuses || typeof statuses !== 'object' || Array.isArray(statuses)) statuses = {};
    (results || []).forEach(function (item) {
        if (!item || !item.ip || !item.port) return;
        var key = item.ip + ':' + item.port;
        var hasFlag = Array.isArray(item.flags) && item.flags.length > 0;
        if (hasFlag || (shellKeys && shellKeys[key])) delete statuses[key];
        else statuses[key] = 'failed';
    });
    try {
        window.localStorage.setItem(targetStatusKey, JSON.stringify(statuses));
    } catch (error) {
        return;
    }
    window.dispatchEvent(new CustomEvent('roundbreaker:target-status', {detail: statuses}));
}

function refreshTargetStatuses(results) {
    $.getJSON('/api/awd/shells').done(function (data) {
        var shellKeys = {};
        (data.shells || []).forEach(function (session) {
            if (session.alive) shellKeys[session.ip + ':' + session.port] = true;
        });
        recordBurstResults(results, shellKeys);
    }).fail(function () {
        recordBurstResults(results, {});
    });
}

function finishFlagBurst() {
    burstRunning = false;
    $('#flag-burst-btn').prop('disabled', false).removeAttr('aria-busy');
    $('.target-burst-button').prop('disabled', false);
}

function pollFlagBurst(jobId) {
    var attempts = 0;
    function tick() {
        $.getJSON('/api/awd/flags/burst/' + encodeURIComponent(jobId))
            .done(function (job) {
                if (job.status === 'RUNNING' || job.status === 'QUEUED') {
                    if (++attempts > 180) {
                        finishFlagBurst();
                        farmToast('爆flag任务仍未结束，请稍后刷新查看结果', true);
                        return;
                    }
                    farmProgress('爆flag：已完成 ' + job.completed + '/' + job.total +
                        '，获得 ' + job.captured + ' 个 Flag');
                    setTimeout(tick, 1000);
                    return;
                }
                finishFlagBurst();
                if (job.status === 'FAILED') {
                    farmToast('爆flag失败：' + (job.error || '未知错误'), true);
                    return;
                }
                var message = '爆flag完成：' + job.completed + '/' + job.total +
                    ' 个目标，获得 ' + job.captured + ' 个 Flag';
                if (!job.captured) message += '（EXP 输出中未匹配到 flag）';
                farmToast(message, !job.captured);
                refreshTargetStatuses(job.results);
                showFlags();
            })
            .fail(function () {
                finishFlagBurst();
                farmToast('读取爆flag任务状态失败', true);
            });
    }
    setTimeout(tick, 800);
}

function runFlagBurst(targets, onlyTargets) {
    if (burstRunning) {
        farmToast('已有爆flag任务正在执行', true);
        return;
    }
    var payload = selectedRoundPayload();
    payload.targets = targets || [];
    if (onlyTargets) payload.only_targets = true;
    burstRunning = true;
    $('#flag-burst-btn').prop('disabled', true).attr('aria-busy', 'true');
    $('.target-burst-button').prop('disabled', true);
    farmProgress(targets && targets.length
        ? '正在对 ' + targets.length + ' 个目标执行 EXP…'
        : '正在执行 EXP…');
    $.ajax({
        url: '/api/awd/flags/burst', method: 'POST', dataType: 'json',
        contentType: 'application/json', data: JSON.stringify(payload)
    }).done(function (job) {
        pollFlagBurst(job.id);
    }).fail(function (xhr) {
        finishFlagBurst();
        farmToast((xhr.responseJSON && xhr.responseJSON.error) || '启动爆flag失败', true);
    });
}

function startFlagBurst() {
    runFlagBurst(manualTargets(), false);
}

window.addEventListener('roundbreaker:burst-target', function (event) {
    var detail = event.detail || {};
    var ip = detail.ip;
    var ports = Array.isArray(detail.ports) ? detail.ports : [];
    if (!ip || !ports.length) return;
    runFlagBurst(ports.map(function (port) {
        return {ip: ip, port: Number(port)};
    }), true);
});

var horseDeployRunning = false;

function finishHorseDeploy() {
    horseDeployRunning = false;
    $('#persistence-btn').prop('disabled', false).removeAttr('aria-busy');
}

function pollHorseDeploy(jobId) {
    var attempts = 0;
    function tick() {
        $.getJSON('/api/awd/horses/deploy/' + encodeURIComponent(jobId))
            .done(function (job) {
                if (job.status === 'RUNNING' || job.status === 'QUEUED') {
                    if (++attempts > 360) {
                        finishHorseDeploy();
                        farmToast('不死马部署仍在执行，请稍后刷新查看', true);
                        return;
                    }
                    farmProgress('不死马部署：' + job.completed + '/' + job.total +
                        (job.current ? '，当前 ' + job.current : ''));
                    setTimeout(tick, 2000);
                    return;
                }
                finishHorseDeploy();
                if (job.status === 'FAILED') {
                    farmToast('不死马部署失败：' + (job.error || '未知错误'), true);
                    return;
                }
                var ready = job.results.filter(function (item) { return item.status === 'READY'; }).length;
                var failed = job.results.filter(function (item) { return item.status === 'FAILED'; });
                var message = '不死马部署完成：' + ready + '/' + job.total + ' 个目标就绪';
                if (failed.length) message += '，失败：' + failed.map(function (item) {
                    return item.ip + ':' + item.port;
                }).join('、');
                farmToast(message, failed.length > 0);
                showFlags();
            })
            .fail(function () {
                finishHorseDeploy();
                farmToast('读取不死马部署状态失败', true);
            });
    }
    setTimeout(tick, 1500);
}

function startHorseDeploy() {
    if (horseDeployRunning) return;
    if (!window.confirm('将对当前轮次所有已拿到 Flag 的目标安装 PHP 并部署 rcm.php，可能耗时数分钟。继续？')) return;
    horseDeployRunning = true;
    $('#persistence-btn').prop('disabled', true).attr('aria-busy', 'true');
    farmProgress('正在部署不死马…');
    $.ajax({
        url: '/api/awd/horses/deploy', method: 'POST', dataType: 'json',
        contentType: 'application/json', data: JSON.stringify(selectedRoundPayload())
    }).done(function (job) {
        pollHorseDeploy(job.id);
    }).fail(function (xhr) {
        finishHorseDeploy();
        farmToast((xhr.responseJSON && xhr.responseJSON.error) || '启动不死马部署失败', true);
    });
}

$(function () {
    var actionDialog = document.getElementById('flag-action-dialog');
    $('#flag-burst-btn').on('click', startFlagBurst);
    $('#persistence-btn').on('click', startHorseDeploy);
    $('#flag-action-close').on('click', function () {
        if (actionDialog) actionDialog.close();
    });
    if (actionDialog) actionDialog.addEventListener('click', function (event) {
        if (event.target === actionDialog) {
            var bounds = actionDialog.getBoundingClientRect();
            if (event.clientX < bounds.left || event.clientX > bounds.right ||
                event.clientY < bounds.top || event.clientY > bounds.bottom) actionDialog.close();
        }
    });
    showFlags();

    $.getJSON('/api/awd/shells').fail(function (xhr) {
        if (xhr.status === 404) {
            farmToast('检测到旧后端进程：爆flag 和持久终端需要重启服务后生效', true);
        }
    });

    $('#show-flags-form').submit(function (event) {
        event.preventDefault();

        setPageNumber(1);
        showFlags();
    });
    var flagResizeTimer;
    $(window).on('resize', function () {
        clearTimeout(flagResizeTimer);
        flagResizeTimer = setTimeout(function () {
            setPageNumber(1);
            showFlags();
        }, 160);
    });

    $('#close-terminal').click(function () {
        detachTerminal();
    });
});
