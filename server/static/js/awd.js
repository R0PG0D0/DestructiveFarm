(function () {
    'use strict';
    var $ = window.jQuery;
    var state = {scheduleId: 0, roundNo: 1, followCurrent: true};
    var settings = {total_rounds: 10};
    var saveTimer, saving = false, saveAgain = false;
    var scanJob = null, scanPreview = null, scanTimer = null;
    let scanRows = [], scanPage = 1, scanPageCount = 1, scanPageRequest = 0;
    let fullScanReady = false, scanPageBusy = false;
    var stateRequest = 0, renderedUploadRound = null;
    var importPending = false;
    var flagRoundEnabled = $('#flag-round-context').length > 0;
    var flagRoundTimer, flagSchedule = null;

    function toast(message) {
        $('#awd-toast').text(message).stop(true, true).fadeIn(120).delay(2200).fadeOut(250);
    }

    function api(url, options) {
        return $.ajax($.extend({url: url, dataType: 'json'}, options || {}));
    }

    function selected() {
        return {round_id: state.scheduleId, round_no: state.roundNo};
    }

    function showHostRecord(record) {
        var target = $('#scan-target-ip');
        if (!target.val()) target.val(record.primary_ip);
    }

    function applyScanPreview(data) {
        scanPreview = data;
        $('#scan-target-ip').val(data.target_ip || data.primary_ip || '').removeAttr('aria-invalid')
            .attr('title', '当前扫描范围：' + (data.cidr || '待确认'));
    }

    function loadScanPreview() {
        var target = $.trim($('#scan-target-ip').val());
        var url = '/api/awd/scans/preview' + (target ? '?target_ip=' + encodeURIComponent(target) : '');
        return api(url).done(applyScanPreview);
    }

    function openPanel(id) {
        var panel = $('#awd-action-panel');
        var section = $('#' + id);
        var wasOpen = section.is(':visible');
        $('.awd-action-section').hide();
        $('.action-btn[aria-controls]').attr('aria-expanded', 'false');
        if (wasOpen) panel.hide();
        else {
            section.show();
            panel.show();
            $('.action-btn[aria-controls="' + id + '"]').attr('aria-expanded', 'true');
        }
    }

    function fillTimeOptions(selector, value) {
        var field = $(selector).empty();
        for (var minute = 0; minute < 1440; minute += 30) {
            var label = ('0' + Math.floor(minute / 60)).slice(-2) + ':' + ('0' + minute % 60).slice(-2);
            field.append($('<option>').val(label).text(label));
        }
        if (!field.find('option[value="' + value + '"]').length) {
            field.append($('<option>').val(value).text(value));
        }
        field.val(value);
    }

    function restoreRoundSelection() {
        if (!state.scheduleId) return;
        try {
            var saved = Number(localStorage.getItem('roundbreaker.round.' + state.scheduleId));
            if (Number.isInteger(saved) && saved >= 1 && saved <= settings.total_rounds) {
                state.roundNo = saved;
                state.followCurrent = false;
            }
        } catch (error) {
            // Private browsing can deny storage; in-session round selection still works.
        }
    }

    function loadSchedule() {
        return api('/api/awd/schedule').done(function (data) {
            if (state.scheduleId !== data.id) {
                state.roundNo = 1;
                state.followCurrent = true;
            }
            state.scheduleId = data.id;
            settings = data;
            if (!flagRoundEnabled) restoreRoundSelection();
            fillTimeOptions('#match-start', data.start_time);
            fillTimeOptions('#match-end', data.end_time);
            $('#match-rounds').val(data.total_rounds);
            loadState();
        }).fail(function () { toast('读取时间设置失败，请重试'); });
    }

    function renderRounds(schedule, current, phase) {
        var previousRound = state.roundNo;
        var total = schedule ? schedule.total_rounds : settings.total_rounds;
        var defaultRound = current !== null ? current : phase === 'ended' ? total : 1;
        if (state.followCurrent) state.roundNo = defaultRound;
        state.roundNo = Math.min(state.roundNo, total);
        var autoLabel = schedule ? '跟随当前 · 第 ' + defaultRound + ' 轮' : '跟随当前';
        var html = flagRoundEnabled ? '<option value="auto">' + autoLabel + '</option>' : '';
        for (var i = 1; i <= total; i++) {
            html += '<option value="' + i + '">第 ' + i + ' 轮' + (i === current ? '（当前）' : '') + '</option>';
        }
        $('#round-select').html(html)
            .val(flagRoundEnabled && state.followCurrent ? 'auto' : String(state.roundNo))
            .prop('disabled', false);
        if (flagRoundEnabled && !schedule) $('#round-select option:not([value=auto])').prop('disabled', true);
        $('#round-total').text('共 ' + total + ' 轮');
        var phases = {not_configured: '未设置', not_started: '未开始', running: '进行中', ended: '已结束'};
        $('#match-phase').text(phases[phase] || '未设置').attr('data-phase', phase);
        $('#round-select').attr('title', '查看第 ' + state.roundNo + ' 轮记录');
        return previousRound !== state.roundNo;
    }

    function syncFlagRound(data) {
        if (!flagRoundEnabled) return;
        flagSchedule = data.schedule;
        setFlagRoundQuery(flagSchedule, state.roundNo, state.followCurrent);
        clearTimeout(flagRoundTimer);
        if (state.followCurrent && Number.isFinite(data.next_round_at) && Number.isFinite(data.server_time)) {
            const delay = Math.max(100, (data.next_round_at - data.server_time) * 1000 + 100);
            flagRoundTimer = setTimeout(loadState, delay);
        }
    }

    function beijingTime(value) {
        const date = new Date(Number(value) * 1000);
        if (!Number.isFinite(date.getTime())) return '未知时间';
        const pieces = new Intl.DateTimeFormat('zh-CN', {
            timeZone: 'Asia/Shanghai', year: 'numeric', month: '2-digit', day: '2-digit',
            hour: '2-digit', minute: '2-digit', second: '2-digit', hourCycle: 'h23'
        }).formatToParts(date);
        const values = Object.fromEntries(pieces.filter(piece => piece.type !== 'literal')
            .map(piece => [piece.type, piece.value]));
        return values.year + '-' + values.month + '-' + values.day + ' ' +
            values.hour + ':' + values.minute + ':' + values.second;
    }

    function renderUploadRecords(records, status) {
        const unique = [], seenHashes = new Set(), nameCounts = new Map();
        for (const record of records || []) {
            if (typeof record?.filename !== 'string' || !record.filename) continue;
            const identity = typeof record.sha256 === 'string' && record.sha256
                ? record.sha256 : String(record.id || record.filename) + ':' + String(record.uploaded_at || '');
            if (seenHashes.has(identity)) continue;
            seenHashes.add(identity);
            unique.push(record);
            nameCounts.set(record.filename, (nameCounts.get(record.filename) || 0) + 1);
        }
        const list = $('#exp-import-list').empty().prop('hidden', !unique.length);
        for (const record of unique) {
            const duplicateName = nameCounts.get(record.filename) > 1;
            const label = duplicateName && record.sha256
                ? record.filename + ' · ' + record.sha256.slice(0, 7) : record.filename;
            const importedAt = beijingTime(record.uploaded_at);
            list.append($('<li>').text(label)
                .attr({'title': '导入时间：' + importedAt + '（北京时间）',
                       'aria-label': label + '，导入时间：' + importedAt + '（北京时间）'}));
        }
        $('#exp-import-summary').text(status || (unique.length ? '本轮已导入' : '本轮暂无导入记录'));
    }

    function loadState() {
        const requestId = ++stateRequest;
        const {round_id, round_no} = selected();
        const scope = round_id + ':' + round_no;
        const isCurrent = () => requestId === stateRequest && round_id === state.scheduleId && round_no === state.roundNo;
        if (renderedUploadRound !== scope) {
            renderedUploadRound = null;
            renderUploadRecords([], '正在读取导入记录…');
        }
        return api('/api/awd/state?round_id=' + encodeURIComponent(round_id) + '&round_no=' + encodeURIComponent(round_no))
            .done(function (data) {
                if (!isCurrent()) return;
                state.scheduleId = data.schedule ? data.schedule.id : state.scheduleId;
                const moved = renderRounds(data.schedule, data.current_round, data.competition_status);
                syncFlagRound(data);
                if (moved || state.scheduleId !== round_id) {
                    loadState();
                    return;
                }
                renderUploadRecords(data.exploits);
                renderedUploadRound = scope;
            })
            .fail(function () {
                if (isCurrent() && renderedUploadRound !== scope) {
                    renderUploadRecords([], '读取导入记录失败');
                }
            });
    }

    $('#round-settings-btn').click(function () { openPanel('round-settings'); });
    $('#exploit-btn').click(function () { openPanel('exploit-import'); });
    $('#round-select').change(function () {
        state.followCurrent = this.value === 'auto';
        if (!state.followCurrent) state.roundNo = Number(this.value);
        if (!flagRoundEnabled && state.scheduleId) {
            try {
                localStorage.setItem('roundbreaker.round.' + state.scheduleId, String(state.roundNo));
            } catch (error) {
                // Preserve manual selection even when browser storage is unavailable.
            }
        }
        if (flagRoundEnabled) {
            clearTimeout(flagRoundTimer);
            setFlagRoundQuery(flagSchedule, state.roundNo, state.followCurrent);
        }
        loadState();
        if (!flagRoundEnabled) showFlags();
    });

    function scanActive(job) {
        return job && ['QUEUED', 'RUNNING', 'CANCELLING'].includes(job.status);
    }

    function updateImportButton() {
        const unavailable = !scanJob || scanActive(scanJob) || !scanJob.host_count;
        let reason;
        if (importPending) reason = '正在导入扫描结果';
        else if (!scanJob) reason = '请先扫描，获得 IP 结果后再导入';
        else if (scanActive(scanJob)) reason = '扫描结束或停止后才能导入';
        else if (!scanJob.host_count) reason = '暂无可导入的 IP';
        else reason = '将扫描结果导入第 ' + scanJob.round_no + ' 轮';
        $('.scan-import-action')
            .prop('disabled', importPending || unavailable)
            .attr({'title': reason, 'aria-busy': String(importPending)})
            .text(importPending ? '导入中…' : '导入目标');
    }

    function renderScan(job) {
        if (scanJob && scanJob.id === job.id && !scanActive(scanJob) && scanActive(job)) return;
        const previous = scanJob;
        scanJob = job;
        if (!previous || previous.id !== job.id) {
            scanPageRequest++;
            scanPage = scanPageCount = 1;
            fullScanReady = scanPageBusy = false;
            updateScanView();
        }
        const labels = {QUEUED: '排队中', RUNNING: '扫描中', CANCELLING: '正在停止', CANCELLED: '已停止', COMPLETED: '已完成', FAILED: '失败', TIMED_OUT: '已超时', INTERRUPTED: '已中断'};
        if (!scanPreview) $('#scan-target-ip').val(job.target_ip || job.source_ip || '');
        $('#scan-target-ip').prop('disabled', scanActive(job));
        if (!fullScanReady && !scanPageBusy) {
            renderScanPreview(job);
            if (scanActive(job)) $('#scan-results-note').text('正在扫描：当前为实时预览，结束后可查看完整结果。');
            else loadScanPage(1);
        }
        $('#scan-start').prop('disabled', scanActive(job) || !scanPreview)
            .text(scanActive(job) ? (labels[job.status] || '扫描中') : '开始扫描');
        $('#scan-cancel').toggle(!!scanActive(job)).prop('disabled', job.status === 'CANCELLING');
        updateImportButton();
        if (job.error && !scanActive(job)) toast(job.error);
        clearTimeout(scanTimer);
        if (scanActive(job)) scanTimer = setTimeout(pollScan, 1500);
    }

    function renderScanPreview(job) {
        const groups = new Map();
        (job.hosts || []).forEach(ip => groups.set(ip, []));
        (job.results || []).forEach(item => {
            if (!groups.has(item.ip)) groups.set(item.ip, []);
            const ports = groups.get(item.ip);
            if (!ports.includes(item.port)) ports.push(item.port);
        });
        scanRows = Array.from(groups).sort((a, b) => {
            const x = a[0].split('.').map(Number), y = b[0].split('.').map(Number);
            for (let i = 0; i < 4; i++) { if (x[i] !== y[i]) return x[i] - y[i]; }
            return 0;
        }).map(([ip, ports]) => ({ip, ports: ports.sort((a, b) => a - b)}));
        renderScanRows();
    }

    function renderScanRows() {
        const table = $('#scan-results');
        const rendered = [];
        const notifyRows = () => table[0].dispatchEvent(new CustomEvent('roundbreaker:scan-port-rows', {
            detail: {id: scanJob.id, ready: fullScanReady, rows: rendered}
        }));
        if (!scanRows.length) {
            table.html('<tr class="empty-state"><td colspan="3"><span class="empty-icon"><svg class="ui-icon" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.5" aria-hidden="true"><rect x="3" y="4" width="18" height="13" rx="2"/><path d="M8 21h8m-4-4v4M7 9h4m-4 3h7"/></svg></span><strong>暂无符合条件的IP</strong></td></tr>');
            notifyRows();
            return;
        }
        const rows = document.createDocumentFragment();
        scanRows.forEach(({ip, ports}) => {
            const row = $('<tr>');
            const address = $('<span class="scan-result-ip">');
            address.append($('<span>').text(ip));
            row.append($('<td class="scan-ip-cell">').append(address));
            const portCell = $('<td>');
            if (ports.length) {
                const list = $('<div class="scan-port-list">');
                ports.forEach(port => list.append($('<span class="scan-port-chip">').text(port)));
                portCell.append(list);
            } else portCell.text('—');
            row.append(portCell);
            const action = $('<td class="scan-row-action">');
            if (!scanActive(scanJob)) {
                const remove = $('<button type="button" class="scan-result-delete">').text('删除')
                    .attr({'aria-label': '删除 ' + ip + ' 的本次探活记录', 'title': '删除本次探活记录'});
                remove.on('click', () => deleteScanIP(ip, remove));
                action.append(remove);
            } else action.text('—');
            row.append(action);
            rows.append(row[0]);
            rendered.push({ip, ports, row: row[0], address: address[0]});
        });
        table.empty().append(rows);
        notifyRows();
    }

    function deleteScanIP(ip, button) {
        if (!scanJob || scanActive(scanJob)) return;
        if (!window.confirm('删除 ' + ip + ' 的本次探活记录？')) return;
        const jobId = scanJob.id;
        button.prop('disabled', true).text('删除中…');
        api('/api/awd/scans/' + encodeURIComponent(jobId) + '/hosts/' + encodeURIComponent(ip), {method: 'DELETE'})
            .done(data => {
                if (!scanJob || scanJob.id !== jobId) return;
                scanRows = scanRows.filter(row => row.ip !== ip);
                scanJob.host_count = data.total_hosts;
                toast('已删除 ' + ip + ' 的本次探活记录');
                renderScanRows();
                loadScanPage(Math.max(1, scanPage));
            })
            .fail(xhr => {
                if (scanJob && scanJob.id === jobId) button.prop('disabled', false).text('删除');
                toast(xhr.responseJSON && xhr.responseJSON.error || '删除失败');
            });
    }

    function updateScanView() {
        $('#scan-page-controls').prop('hidden', scanPageCount < 2);
        $('#scan-page-label').text('第 ' + scanPage + ' / ' + scanPageCount + ' 页');
        $('#scan-prev-page').prop('disabled', scanPageBusy || scanPage <= 1);
        $('#scan-next-page').prop('disabled', scanPageBusy || scanPage >= scanPageCount);
    }

    function loadScanPage(page) {
        if (!scanJob || scanActive(scanJob) || scanPageBusy) return;
        const jobId = scanJob.id;
        const requestId = ++scanPageRequest;
        const isCurrent = () => scanJob && scanJob.id === jobId && scanPageRequest === requestId;
        scanPageBusy = true;
        updateScanView();
        $('#scan-results-note').text('正在读取扫描结果…');
        api('/api/awd/scans/' + encodeURIComponent(jobId) + '/results?page=' + page)
            .done(data => {
                if (!isCurrent()) return;
                scanRows = data.rows;
                scanPage = data.page;
                scanPageCount = data.page_count;
                fullScanReady = true;
                $('#scan-results-note').text('');
                renderScanRows();
            }).fail(() => {
                if (isCurrent()) $('#scan-results-note').text(fullScanReady
                    ? '读取分页失败，请重试。' : '读取完整结果失败，当前只显示预览。重新打开探活可重试。');
            }).always(() => {
                if (!isCurrent()) return;
                scanPageBusy = false;
                updateScanView();
            });
    }

    $('#scan-results')[0].addEventListener('roundbreaker:scan-ports-pruned', event => {
        const detail = event.detail || {};
        if (!scanJob || scanActive(scanJob) || detail.id !== scanJob.id) return;
        const port = Number(detail.port);
        const updated = new Set(Array.isArray(detail.ips) ? detail.ips : []);
        if (Number.isInteger(port) && updated.size) {
            scanRows = scanRows.map(row => updated.has(row.ip)
                ? Object.assign({}, row, {ports: [port]}) : row);
            renderScanRows();
        }
        loadScanPage(Math.max(1, scanPage));
    });

    $('#scan-prev-page').click(() => loadScanPage(scanPage - 1));
    $('#scan-next-page').click(() => loadScanPage(scanPage + 1));

    function pollScan() {
        if (!scanJob) return;
        const id = scanJob.id;
        api('/api/awd/scans/' + id).done(job => {
            if (scanJob && scanJob.id === id) renderScan(job);
        }).fail(() => {
            $('#scan-start').text('正在重连');
            scanTimer = setTimeout(pollScan, 3000);
        });
    }

    $('#probe-btn').attr({'aria-controls': 'network-scan', 'aria-expanded': 'false'}).click(function () {
        openPanel('network-scan');
        if (!$('#network-scan').is(':visible')) return;
        if (scanJob && !scanActive(scanJob) && !fullScanReady) loadScanPage(1);
        loadScanPreview().done(() => {
            $('#scan-start').prop('disabled', !!scanActive(scanJob));
        }).fail(xhr => {
            $('#scan-target-ip').attr('aria-invalid', 'true');
            toast(xhr.responseJSON && xhr.responseJSON.error || '读取扫描范围失败');
            $('#scan-start').prop('disabled', true);
        });
    });

    $('#scan-target-ip').on('input', function () {
        $(this).removeAttr('aria-invalid');
        if (!scanActive(scanJob) && $.trim(this.value)) $('#scan-start').prop('disabled', false);
    });

    $('#scan-start').click(function () {
        if (scanActive(scanJob)) return;
        var start = $(this).prop('disabled', true);
        loadScanPreview().done(data => {
            api('/api/awd/scans', {method: 'POST', contentType: 'application/json',
                data: JSON.stringify(Object.assign(selected(), {
                    target_ip: data.target_ip,
                    confirmed_cidr: data.cidr
                }))})
                .done(job => { renderScan(job); })
                .fail(xhr => {
                    if (xhr.responseJSON && xhr.responseJSON.job) renderScan(xhr.responseJSON.job);
                    else start.prop('disabled', false);
                    toast(xhr.responseJSON && xhr.responseJSON.error || '启动扫描失败');
                });
        }).fail(xhr => {
            $('#scan-target-ip').attr('aria-invalid', 'true');
            start.prop('disabled', false);
            toast(xhr.responseJSON && xhr.responseJSON.error || '读取扫描范围失败');
        });
    });

    $('#scan-cancel').click(function () {
        if (scanJob) api('/api/awd/scans/' + scanJob.id + '/cancel', {method: 'POST'}).done(renderScan);
    });

    $('.scan-import-action').click(function () {
        if (importPending || !scanJob || scanActive(scanJob) || !scanJob.host_count) return;
        importPending = true;
        updateImportButton();
        api('/api/awd/scans/' + scanJob.id + '/import', {method: 'POST', timeout: 30000}).done(data => {
            toast('已导入第 ' + data.round_no + ' 轮：新增 ' + data.added + ' 个目标');
            loadState();
        }).fail(xhr => toast(xhr.responseJSON && xhr.responseJSON.error || '导入失败'))
          .always(() => { importPending = false; updateImportButton(); });
    });

    $(document).on('keydown', function (event) {
        if (event.key === 'Escape') {
            $('#awd-action-panel').hide();
            $('.awd-action-section').hide();
            $('.action-btn[aria-controls]').attr('aria-expanded', 'false');
        }
    });

    function saveSchedule() {
        if (saving) { saveAgain = true; return; }
        saving = true;
        $('#round-form').attr('aria-busy', 'true');
        var payload = {start_time: $('#match-start').val(), end_time: $('#match-end').val(), total_rounds: $('#match-rounds').val()};
        api('/api/awd/schedule', {method: 'PUT', contentType: 'application/json', data: JSON.stringify(payload)})
            .done(function (data) {
                state.scheduleId = data.id;
                settings = data;
                loadState();
            })
            .fail(function (xhr) { toast(xhr.responseJSON && xhr.responseJSON.error || '保存失败，请重新选择'); })
            .always(function () {
                $('#round-form').attr('aria-busy', 'false');
                saving = false;
                if (saveAgain) { saveAgain = false; saveSchedule(); }
            });
    }
    $('#round-form').submit(function (event) { event.preventDefault(); });
    $('#round-form select, #round-form input').on('change', function () {
        clearTimeout(saveTimer);
        saveTimer = setTimeout(saveSchedule, 250);
    });

    $('#exploit-form').submit(function (event) {
        event.preventDefault();
        var data = new FormData(this);
        data.append('round_id', state.scheduleId);
        data.append('round_no', state.roundNo);
        api('/api/awd/exploits', {method: 'POST', data: data, processData: false, contentType: false})
            .done(function (response) { toast('EXP已导入：' + response.filename); event.target.reset(); loadState(); })
            .fail(function (xhr) { toast(xhr.responseJSON && xhr.responseJSON.error || 'EXP导入失败'); });
    });

    var resetDialog = document.getElementById('reset-dialog');
    var resetBusy = false;

    function clearResetBrowserState() {
        try {
            var keys = [];
            for (var index = 0; index < localStorage.length; index++) keys.push(localStorage.key(index));
            keys.forEach(function (key) {
                if (key === 'roundbreaker.manual-endpoints.v1' ||
                    (key && key.indexOf('roundbreaker.round.') === 0)) localStorage.removeItem(key);
            });
        } catch (error) {
            // The server reset remains complete even if a privacy mode blocks localStorage.
        }
    }

    function closeResetDialog() {
        if (resetDialog && resetDialog.open) resetDialog.close();
    }

    $('#reset-btn').click(function () {
        $('#reset-confirm').prop('checked', false);
        $('#reset-submit').prop('disabled', true).removeAttr('aria-busy');
        if (resetDialog && !resetDialog.open) resetDialog.showModal();
    });
    $('#reset-close, #reset-cancel').click(closeResetDialog);
    $('#reset-confirm').change(function () {
        $('#reset-submit').prop('disabled', !this.checked || resetBusy);
    });
    $('#reset-form').submit(function (event) {
        event.preventDefault();
        if (resetBusy || !$('#reset-confirm').prop('checked')) return;
        resetBusy = true;
        $('#reset-submit').prop('disabled', true).attr('aria-busy', 'true');
        api('/api/awd/reset', {method: 'POST', contentType: 'application/json',
            data: JSON.stringify({confirm: 'RESET'})})
            .done(function () {
                clearResetBrowserState();
                clearTimeout(scanTimer);
                clearTimeout(flagRoundTimer);
                closeResetDialog();
                window.location.reload();
            })
            .fail(function (xhr) {
                toast(xhr.responseJSON && xhr.responseJSON.error || '重置失败，请重试');
                $('#reset-submit').prop('disabled', false).removeAttr('aria-busy');
            })
            .always(function () { resetBusy = false; });
    });


    loadSchedule();
    updateImportButton();
    api('/api/awd/scans/latest').done(data => {
        if (data.job && (!scanJob || scanJob.id === data.job.id)) renderScan(data.job);
    });
    // Refresh time-derived metadata, without changing a manually chosen history round.
    setInterval(function () {
        if (!document.hidden) loadState();
    }, 15000);
    api('/api/awd/probe').done(function (data) {
        if (data.record && !scanPreview) {
            showHostRecord(data.record);
        }
    });
}());
