(function () {
    'use strict';

    const toggle = document.getElementById('scan-port-select');
    const panel = document.getElementById('scan-port-filter');
    const form = document.getElementById('scan-port-filter-form');
    const input = document.getElementById('scan-port-input');
    const apply = form.querySelector('button[type=submit]');
    const summary = document.getElementById('scan-selection-summary');
    const all = document.getElementById('scan-select-every-ip');
    const manualBody = document.getElementById('scan-manual-results');
    const scanBody = document.getElementById('scan-results');

    apply.textContent = '剔除';

    let active = false, manualRows = [], scanRows = [], scanId = null, scanReady = false, applying = false;
    const chosen = new Set();
    let feedback = '', failed = false;

    function selectableIPs() {
        return new Set([...manualRows, ...(scanReady ? scanRows : [])].map(record => record.ip));
    }

    function updateControls() {
        const available = selectableIPs();
        for (const ip of chosen) {
            if (!available.has(ip)) chosen.delete(ip);
        }
        const allChecked = available.size > 0 && chosen.size === available.size;
        toggle.disabled = applying || (!active && !available.size);
        toggle.title = applying ? '正在保存端口剔除结果' :
            (active ? '退出端口剔除模式' : (available.size ? '保留指定端口' : '暂无可选择的 IP'));
        toggle.setAttribute('aria-pressed', String(active));
        all.hidden = !active;
        all.disabled = applying || !available.size;
        all.title = '选择当前表格中的所有 IP';
        all.textContent = allChecked ? '取消全选' : '一键全选';
        all.setAttribute('aria-pressed', String(allChecked));
        apply.disabled = applying || !chosen.size;
        summary.dataset.error = String(failed);
        summary.textContent = (feedback || '勾选 IP 后输入要保留的端口。人工与扫描端口都会保存。') +
            ' · 已选 ' + chosen.size + ' 个 IP';
    }

    function markRows() {
        for (const {ip, row, address} of [...manualRows, ...scanRows]) {
            const box = address.querySelector('.scan-row-check');
            if (box) box.checked = chosen.has(ip);
            row.classList.toggle('scan-row-picked', Boolean(box && box.checked));
        }
        updateControls();
    }

    function renderRows() {
        for (const [rows, source, selectable] of [[manualRows, '人工导入', true], [scanRows, '扫描', scanReady]]) {
            for (const {ip, address} of rows) {
                const prior = address.querySelector('.scan-row-check');
                if (prior) prior.remove();
                if (!active || !selectable) continue;
                const box = document.createElement('input');
                box.className = 'scan-row-check';
                box.type = 'checkbox';
                box.setAttribute('aria-label', '选择 ' + ip + '（' + source + '）');
                box.addEventListener('change', () => {
                    if (box.checked) chosen.add(ip);
                    else chosen.delete(ip);
                    feedback = '';
                    failed = false;
                    markRows();
                });
                address.prepend(box);
            }
        }
        markRows();
    }

    toggle.addEventListener('click', () => {
        if (applying) return;
        active = !active;
        panel.hidden = !active;
        feedback = '';
        failed = false;
        if (active) input.focus();
        else {
            chosen.clear();
            form.reset();
            input.removeAttribute('aria-invalid');
        }
        renderRows();
    });

    all.addEventListener('click', () => {
        if (applying) return;
        const available = selectableIPs();
        if (available.size === chosen.size) chosen.clear();
        else for (const ip of available) chosen.add(ip);
        feedback = '';
        failed = false;
        markRows();
    });

    input.addEventListener('input', () => {
        input.removeAttribute('aria-invalid');
        feedback = '';
        failed = false;
        updateControls();
    });

    async function persistScanPorts(ips, port) {
        const response = await fetch('/api/awd/scans/' + encodeURIComponent(scanId) + '/ports', {
            method: 'PATCH',
            credentials: 'same-origin',
            headers: {'Content-Type': 'application/json', 'Accept': 'application/json'},
            body: JSON.stringify({ips, port})
        });
        const data = await response.json().catch(() => ({}));
        if (!response.ok) throw new Error(data.error || '保存扫描端口失败');
        return data;
    }

    form.addEventListener('submit', async event => {
        event.preventDefault();
        if (!active || !chosen.size || applying) return;
        const value = input.value.trim();
        const port = Number(value);
        if (!/^[0-9]{1,5}$/.test(value) || port < 1 || port > 65535) {
            input.setAttribute('aria-invalid', 'true');
            feedback = '请输入一个 1–65535 之间的整数端口。';
            failed = true;
            input.focus();
            updateControls();
            return;
        }
        input.removeAttribute('aria-invalid');

        let manualResult = {removed: 0, skipped: 0};
        const manualIPs = manualRows.filter(row => chosen.has(row.ip)).map(row => row.ip);
        if (manualIPs.length) {
            manualBody.dispatchEvent(new CustomEvent('roundbreaker:prune-manual-ports', {detail:{
                ips: manualIPs, port, report: result => { manualResult = result; }
            }}));
        }
        const scanIPs = scanReady ? scanRows.filter(row => chosen.has(row.ip)).map(row => row.ip) : [];
        let scanResult = {changed_ips: [], unchanged_ips: [], skipped_ips: [], removed_ports: 0};
        let scanError = '';
        if (scanIPs.length) {
            applying = true;
            feedback = '正在保存扫描端口…';
            failed = false;
            updateControls();
            try {
                scanResult = await persistScanPorts(scanIPs, port);
                if (scanResult.changed_ips.length) {
                    scanBody.dispatchEvent(new CustomEvent('roundbreaker:scan-ports-pruned', {detail:{
                        id: scanId, ips: scanResult.changed_ips, port
                    }}));
                }
            } catch (error) {
                scanError = error && error.message || '保存扫描端口失败';
            }
        }
        const skipped = manualResult.skipped + scanResult.skipped_ips.length;
        const counts = [];
        if (manualResult.removed) counts.push('已剔除 ' + manualResult.removed + ' 个人工端口');
        if (scanResult.changed_ips.length) {
            counts.push('已保存 ' + scanResult.changed_ips.length + ' 条扫描记录，剔除 ' + scanResult.removed_ports + ' 个扫描端口');
        }
        if (scanResult.unchanged_ips.length) counts.push(scanResult.unchanged_ips.length + ' 条扫描记录已符合端口 ' + port);
        if (skipped) counts.push(skipped + ' 条记录未发现端口 ' + port + '，保留原样');
        if (manualResult.error) counts.push('人工端口保存失败，原记录保留');
        if (scanError) counts.push(scanError);
        feedback = (counts.length ? counts.join('；') : '没有其他端口需要剔除') + '。';
        failed = Boolean(manualResult.error || scanError);
        applying = false;
        renderRows();
    });

    manualBody.addEventListener('roundbreaker:manual-port-rows', event => {
        manualRows = event.detail;
        renderRows();
    });

    scanBody.addEventListener('roundbreaker:scan-port-rows', event => {
        const {id, ready, rows} = event.detail;
        scanId = id;
        scanReady = ready;
        scanRows = rows;
        renderRows();
    });

    updateControls();
}());
