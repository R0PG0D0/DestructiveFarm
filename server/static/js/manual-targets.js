(function () {
    'use strict';

    const key = 'roundbreaker.manual-endpoints.v1';
    const statusKey = 'roundbreaker.target-status.v1';
    const dialog = document.getElementById('manual-target-dialog');
    const form = document.getElementById('manual-target-form');
    const ipInput = document.getElementById('manual-target-ip');
    const portInput = document.getElementById('manual-target-port');
    const message = document.getElementById('manual-target-message');
    const tableBody = document.getElementById('scan-manual-results');
    const status = document.getElementById('manual-target-status');
    const openButton = document.getElementById('manual-target-open');

    function normalizeIP(value) {
        if (/^(?:0|[1-9][0-9]{0,2})(?:\.(?:0|[1-9][0-9]{0,2})){3}$/.test(value) &&
            value.split('.').every(part => Number(part) <= 255)) return value;
        if (!value.includes(':') || !/^[0-9a-f:.]+$/i.test(value)) return null;
        try {
            // URL parses and canonicalizes IPv6; it does not open a connection.
            return new URL('http://[' + value + ']/').hostname.slice(1, -1);
        } catch {
            return null;
        }
    }

    function loadRecords() {
        const saved = JSON.parse(window.localStorage.getItem(key) ?? '[]');
        if (!Array.isArray(saved)) throw new Error('Invalid local records');
        return saved;
    }

    function loadStatuses() {
        try {
            const saved = JSON.parse(window.localStorage.getItem(statusKey) ?? '{}');
            return saved && typeof saved === 'object' && !Array.isArray(saved) ? saved : {};
        } catch {
            return {};
        }
    }

    function saveStatuses(statuses) {
        try {
            window.localStorage.setItem(statusKey, JSON.stringify(statuses));
        } catch {
            // Status is only a UI hint; ignore storage failures.
        }
    }

    function clearStatusesForIP(ip) {
        const statuses = loadStatuses();
        let changed = false;
        for (const keyName of Object.keys(statuses)) {
            if (keyName.startsWith(ip + ':')) { delete statuses[keyName]; changed = true; }
        }
        if (changed) saveStatuses(statuses);
    }

    function announce(text, error = false) {
        status.classList.toggle('sr-only', !error);
        status.classList.toggle('scan-manual-error', error);
        status.textContent = text;
    }

    function deleteManualIP(ip, rowIndex) {
        if (!window.confirm('删除 ' + ip + ' 的人工导入记录（含该 IP 的所有手动端口）？')) return;
        try {
            const remaining = loadRecords().filter(entry => entry.ip !== ip);
            window.localStorage.setItem(key, JSON.stringify(remaining));
            clearStatusesForIP(ip);
            renderRecords(remaining);
            const actions = tableBody.querySelectorAll('.scan-manual-delete');
            const next = actions[Math.min(rowIndex, actions.length - 1)] || openButton;
            next.focus();
            announce('已删除 ' + ip + ' 的人工导入记录。');
        } catch {
            announce('删除失败，请检查浏览器的站点存储设置。', true);
        }
    }

    function renderRecords(saved) {
        const statuses = loadStatuses();
        const byIP = new Map();
        for (const {ip, port} of saved) {
            if (!byIP.has(ip)) byIP.set(ip, new Set());
            byIP.get(ip).add(port);
        }
        const fragment = document.createDocumentFragment();
        const rendered = [];
        for (const [ip, ports] of byIP) {
            const row = document.createElement('tr');
            row.className = 'scan-manual-row';
            const address = row.insertCell();
            address.className = 'scan-ip-cell';
            const addressBody = document.createElement('span');
            addressBody.className = 'scan-result-ip';
            const ipLabel = document.createElement('span');
            ipLabel.textContent = ip;
            addressBody.append(ipLabel);
            const failed = [...ports].some(port => statuses[ip + ':' + port] === 'failed');
            if (failed) {
                const badge = document.createElement('span');
                badge.className = 'target-status target-status-failed';
                badge.textContent = '未攻克';
                badge.title = '最近一次爆flag未获得 Flag，且没有可用的 Shell';
                addressBody.append(badge);
            }
            address.append(addressBody);
            const portCell = row.insertCell();
            const sortedPorts = [...ports].sort((a, b) => a - b);
            const values = document.createElement('span');
            values.className = 'scan-manual-port-values';
            values.textContent = sortedPorts.join('、');
            portCell.append(values);
            const source = document.createElement('span');
            source.className = 'scan-manual-source';
            source.textContent = 'human';
            source.title = '人工导入';
            portCell.append(source);
            const action = row.insertCell();
            action.className = 'scan-row-action';
            if (failed) {
                const retry = document.createElement('button');
                retry.type = 'button';
                retry.className = 'target-burst-button';
                retry.textContent = '爆flag';
                retry.title = '只对 ' + ip + ' 重新执行 EXP';
                retry.setAttribute('aria-label', '只对 ' + ip + ' 重新执行爆flag');
                retry.addEventListener('click', () => {
                    window.dispatchEvent(new CustomEvent('roundbreaker:burst-target', {
                        detail: {ip: ip, ports: sortedPorts}
                    }));
                });
                action.append(retry);
            }
            const remove = document.createElement('button');
            remove.type = 'button';
            remove.className = 'scan-manual-delete';
            remove.textContent = '删除';
            remove.setAttribute('aria-label', '删除 ' + ip + ' 的人工导入记录');
            remove.addEventListener('click', () => deleteManualIP(ip, row.sectionRowIndex));
            action.append(remove);
            fragment.append(row);
            rendered.push({ip, ports: sortedPorts, row, address: addressBody});
        }
        tableBody.replaceChildren(fragment);
        tableBody.hidden = byIP.size === 0;
        tableBody.dispatchEvent(new CustomEvent('roundbreaker:manual-port-rows', {detail: rendered}));
    }

    tableBody.addEventListener('roundbreaker:prune-manual-ports', event => {
        const {ips, port, report} = event.detail;
        try {
            const selected = new Set(ips);
            const saved = loadRecords();
            const matched = new Set(saved.filter(entry => selected.has(entry.ip) && entry.port === port)
                .map(entry => entry.ip));
            const updated = saved.filter(entry => !matched.has(entry.ip) || entry.port === port);
            const removed = saved.length - updated.length;
            if (removed) {
                window.localStorage.setItem(key, JSON.stringify(updated));
                const kept = new Set(updated.map(entry => entry.ip + ':' + entry.port));
                const statuses = loadStatuses();
                let changed = false;
                for (const entry of saved) {
                    const statusName = entry.ip + ':' + entry.port;
                    if (!kept.has(statusName) && statuses[statusName]) {
                        delete statuses[statusName];
                        changed = true;
                    }
                }
                if (changed) saveStatuses(statuses);
                renderRecords(updated);
            }
            report({removed, skipped: selected.size - matched.size});
        } catch {
            report({removed: 0, skipped: 0, error: true});
        }
    });

    function refreshRecords() {
        try {
            renderRecords(loadRecords());
            return true;
        } catch {
            return false;
        }
    }

    function showMessage(text, error = false, input) {
        message.textContent = text;
        message.dataset.error = String(error);
        if (input) {
            input.setAttribute('aria-invalid', 'true');
            input.focus();
        }
    }

    openButton.addEventListener('click', () => {
        showMessage('');
        dialog.showModal();
        if (!refreshRecords()) {
            showMessage('读取本地记录失败，请检查浏览器的站点存储设置。', true);
        }
    });
    document.getElementById('manual-target-close').addEventListener('click', () => dialog.close());
    dialog.addEventListener('keydown', event => {
        if (event.key === 'Escape') event.stopPropagation();
    });

    for (const input of [ipInput, portInput]) {
        input.addEventListener('input', () => input.removeAttribute('aria-invalid'));
    }
    form.addEventListener('submit', event => {
        event.preventDefault();
        ipInput.removeAttribute('aria-invalid');
        portInput.removeAttribute('aria-invalid');
        const ip = normalizeIP(ipInput.value.trim());
        if (!ip) {
            showMessage('请输入有效的 IPv4 或 IPv6 地址。', true, ipInput);
            return;
        }
        const parts = portInput.value.split(/[\s,，、;；]+/).filter(Boolean);
        if (!parts.length || parts.some(part => !/^[0-9]{1,5}$/.test(part) || Number(part) < 1 || Number(part) > 65535)) {
            showMessage('端口须为 1–65535 的整数，多个端口用逗号、空格或换行分隔。', true, portInput);
            return;
        }
        const ports = new Set(parts.map(Number));
        try {
            const saved = loadRecords();
            const existing = new Set(saved.filter(entry => entry.ip === ip).map(entry => entry.port));
            const additions = [...ports].filter(port => !existing.has(port)).map(port => ({ip, port}));
            if (!additions.length) {
                renderRecords(saved);
                showMessage('所填端口均已导入。');
                return;
            }
            const updated = additions.concat(saved);
            window.localStorage.setItem(key, JSON.stringify(updated));
            renderRecords(updated);
            form.reset();
            dialog.close();
            announce('已为 IP ' + ip + ' 导入 ' + additions.length + ' 个端口。');
        } catch {
            showMessage('保存失败，请检查浏览器的站点存储设置。', true);
        }
    });

    refreshRecords();
    window.addEventListener('roundbreaker:target-status', refreshRecords);
    window.addEventListener('storage', event => {
        if (event.key === key || event.key === statusKey || event.key === null) refreshRecords();
    });
}());
