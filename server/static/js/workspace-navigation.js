const workspaceThemeKey = 'roundbreaker-workspace-theme';
const workspaceThemeRoot = document.documentElement;

try {
    if (localStorage.getItem(workspaceThemeKey) === 'dark') {
        workspaceThemeRoot.dataset.workspaceTheme = 'dark';
    }
} catch {
    // The toggle still works for this page when the browser blocks storage.
}

document.addEventListener('DOMContentLoaded', () => {
    const button = document.getElementById('workspace-theme');

    function updateButton() {
        const dark = workspaceThemeRoot.dataset.workspaceTheme === 'dark';
        const label = dark ? '切换到白天模式' : '切换到夜间模式';
        button.setAttribute('aria-pressed', String(dark));
        button.setAttribute('aria-label', label);
        button.title = label;
    }

    updateButton();
    button.addEventListener('click', () => {
        const theme = workspaceThemeRoot.dataset.workspaceTheme === 'dark' ? 'light' : 'dark';
        workspaceThemeRoot.dataset.workspaceTheme = theme;
        updateButton();
        try {
            localStorage.setItem(workspaceThemeKey, theme);
        } catch {
            // Keep the selected theme for this page.
        }
    });
});
