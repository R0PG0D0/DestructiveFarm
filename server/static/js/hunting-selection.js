// History navigation may restore the previous selection after HTML parsing.
window.addEventListener('pageshow', () => {
    document.getElementById('hunting-cve').value = '';
    document.getElementById('hunting-look-selection').value = '';
});
