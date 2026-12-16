document.querySelectorAll('[data-test-url]').forEach(button => {
    const card = button.closest('.settings-card');
    const result = button.nextElementSibling;
    let active;

    card.addEventListener('input', () => {
        active?.abort();
        result.textContent = '';
    });

    button.addEventListener('click', async () => {
        const data = new URLSearchParams();
        for (const field of card.querySelectorAll('[name]')) {
            if (field.type !== 'checkbox' || field.checked) data.set(field.name, field.value);
        }
        const saving = button.hasAttribute('data-save-agent');
        const submit = button.form.querySelector('[type=submit]');
        if (saving) {
            data.set('save_agent', '1');
            submit.disabled = true;
            card.querySelectorAll('[name]').forEach(field => field.disabled = true);
        }
        active = new AbortController();
        button.disabled = true;
        button.textContent = '测试中…';
        result.textContent = '';
        const timer = setTimeout(() => active.abort('timeout'), 30000);
        try {
            const response = await fetch(button.dataset.testUrl, {
                method: 'POST', body: data, signal: active.signal, redirect: 'error'
            });
            const status = await response.json();
            if (saving && status.ok) {
                const badge = card.querySelector('.settings-state');
                badge.textContent = '已配置';
                badge.classList.add('is-set');
                const input = card.querySelector('#agent_key');
                input.value = '';
                input.placeholder = '留空则保留原 Key';
                card.querySelector('.settings-clear').hidden = false;
                button.removeAttribute('data-save-agent');
                button.setAttribute('aria-label', 'Agent 测试连接');
            }
            result.dataset.state = status.ok ? 'ok' : 'error';
            result.textContent = status.ok ? status.message + ' · ' + status.elapsed_ms + ' ms' : status.message;
        } catch {
            result.dataset.state = 'error';
            if (!active.signal.aborted) result.textContent = '请求失败，请检查登录状态和网络。';
            else if (active.signal.reason === 'timeout') result.textContent = '连接超时，请稍后重试。';
        } finally {
            clearTimeout(timer);
            active = null;
            button.disabled = false;
            if (saving) {
                submit.disabled = false;
                card.querySelectorAll('[name]').forEach(field => field.disabled = false);
            }
            button.textContent = button.hasAttribute('data-save-agent') ? '测试并保存' : '测试连接';
        }
    });
});
