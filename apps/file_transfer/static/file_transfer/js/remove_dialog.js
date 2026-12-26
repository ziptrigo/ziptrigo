/**
 * `askToRemove({title, body, blocked})` shows `remove_dialog.html` and is a promise of whether to go on.
 * `blocked`: it can't be done, and the dialog only says why. The browser gives the focus back to what
 * had it.
 */
function askToRemove(question) {
    const dialog = document.getElementById('remove-dialog');
    const cancel = document.getElementById('remove-dialog-cancel');
    const confirm = document.getElementById('remove-dialog-confirm');
    document.getElementById('remove-dialog-title').textContent = question.title;
    document.getElementById('remove-dialog-body').textContent = question.body;
    cancel.textContent = question.blocked ? 'Close' : 'Cancel';
    confirm.hidden = !!question.blocked;
    return new Promise(function (resolve) {
        dialog.returnValue = '';
        cancel.onclick = function () { dialog.close(); };
        confirm.onclick = function () { dialog.close('remove'); };
        dialog.onclick = function (event) { if (event.target === dialog) dialog.close(); };
        dialog.onclose = function () { resolve(dialog.returnValue === 'remove'); };
        dialog.showModal();
        cancel.focus();
    });
}
