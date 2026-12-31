// Hamburger menu toggle
const hamburgerBtn = document.getElementById('hamburgerBtn');
const searchInput = document.getElementById('searchInput');
const composeBtn = document.getElementById('composeBtn');

const sidebar = document.getElementById('sidebar');
const sidebarOverlay = document.getElementById('sidebarOverlay');

function setSidebar(open) {
    sidebar.classList.toggle('open', open);
    sidebarOverlay.classList.toggle('open', open);
    sidebar.setAttribute('aria-hidden', String(!open));
    hamburgerBtn.setAttribute('aria-expanded', String(open));
    document.body.classList.toggle('no-scroll', open);
}

hamburgerBtn.addEventListener('click', function() {
    setSidebar(true);
});

sidebarOverlay.addEventListener('click', function() {
    setSidebar(false);
});

document.addEventListener('keydown', function(e) {
    if (e.key === 'Escape') {
        setSidebar(false);
        setComposeSheet(false);
        clearSelection();
    }
});

// Long-press selection
const LONG_PRESS_MS = 500;
const MOVE_TOLERANCE = 10;
const mailItems = Array.from(document.querySelectorAll('.mail-item[data-mail-id]'));
const selectedIds = new Set();
const selectCount = document.getElementById('selectCount');
const selectAllBtn = document.getElementById('selectAllBtn');
const bulkMarkBtn = document.getElementById('bulkMarkBtn');
const bulkMarkAction = document.getElementById('bulkMarkAction');
const selectMore = document.getElementById('selectMore');
let pressTimer = null;
let pressStart = null;
let suppressNextClick = false;

function renderSelection() {
    const selecting = selectedIds.size > 0;
    document.body.classList.toggle('selecting', selecting);
    mailItems.forEach(item => item.classList.toggle('selected', selectedIds.has(item.dataset.mailId)));
    selectCount.textContent = selectedIds.size;

    const allSelected = selecting && selectedIds.size === mailItems.length;
    selectAllBtn.setAttribute('aria-pressed', String(allSelected));

    const allUnread = selecting && mailItems
        .filter(item => selectedIds.has(item.dataset.mailId))
        .every(item => item.dataset.unread === '1');
    bulkMarkBtn.classList.toggle('mark-read', allUnread);
    bulkMarkBtn.setAttribute('aria-label', allUnread ? 'Mark as read' : 'Mark as unread');
    bulkMarkAction.value = allUnread ? 'read' : 'unread';

    // The three dots edit one mail; with more than one selected they dim and only explain why.
    const canEdit = selectedIds.size === 1;
    selectMore.classList.toggle('select-btn-dim', !canEdit);
    selectMore.setAttribute('aria-disabled', String(!canEdit));
}

function toggleSelected(item) {
    const id = item.dataset.mailId;
    if (selectedIds.has(id)) selectedIds.delete(id);
    else selectedIds.add(id);
    renderSelection();
}

function clearSelection() {
    if (!selectedIds.size) return;
    selectedIds.clear();
    renderSelection();
}

function cancelPress() {
    clearTimeout(pressTimer);
    pressTimer = null;
    pressStart = null;
}

mailItems.forEach(function(item) {
    item.addEventListener('pointerdown', function(e) {
        if (e.pointerType === 'mouse' && e.button !== 0) return;
        suppressNextClick = false;
        pressStart = { x: e.clientX, y: e.clientY };
        pressTimer = setTimeout(function() {
            pressTimer = null;
            suppressNextClick = true;
            if (navigator.vibrate) navigator.vibrate(15);
            toggleSelected(item);
        }, LONG_PRESS_MS);
    });

    item.addEventListener('pointermove', function(e) {
        if (pressStart && Math.hypot(e.clientX - pressStart.x, e.clientY - pressStart.y) > MOVE_TOLERANCE) {
            cancelPress();
        }
    });

    ['pointerup', 'pointercancel', 'pointerleave'].forEach(type => item.addEventListener(type, cancelPress));

    item.addEventListener('contextmenu', e => e.preventDefault());

    item.addEventListener('click', function(e) {
        if (suppressNextClick) {
            suppressNextClick = false;
            e.preventDefault();
            return;
        }
        if (selectedIds.size || e.target.closest('.mail-avatar-wrap')) {
            e.preventDefault();
            toggleSelected(item);
        }
    });
});

window.addEventListener('scroll', cancelPress, { passive: true });
document.getElementById('selectExit').addEventListener('click', clearSelection);

selectAllBtn.addEventListener('click', function() {
    if (selectedIds.size === mailItems.length) {
        selectedIds.clear();
    } else {
        mailItems.forEach(item => selectedIds.add(item.dataset.mailId));
    }
    renderSelection();
});

['bulkDeleteForm', 'bulkMarkForm'].forEach(function(formId) {
    const form = document.getElementById(formId);
    form.addEventListener('submit', function() {
        form.querySelectorAll('input[name="ids"]').forEach(input => input.remove());
        selectedIds.forEach(function(id) {
            const input = document.createElement('input');
            input.type = 'hidden';
            input.name = 'ids';
            input.value = id;
            form.appendChild(input);
        });
    });
});

const infoToast = document.getElementById('infoToast');
let infoToastTimer = null;

function showInfo(message) {
    infoToast.textContent = message;
    infoToast.classList.remove('hidden');
    clearTimeout(infoToastTimer);
    infoToastTimer = setTimeout(() => infoToast.classList.add('hidden'), 2500);
}

selectMore.addEventListener('click', function() {
    if (selectedIds.size !== 1) {
        showInfo('Select only one mail to edit');
        return;
    }
    const id = selectedIds.values().next().value;
    const item = mailItems.find(el => el.dataset.mailId === id);
    if (item) openEditSheet(item);
});

// Show each email's time in the visitor's own time zone: today -> "3:20 PM", other days -> "Dec 23".
document.querySelectorAll('time.mail-time[datetime]').forEach(function(el) {
    const when = new Date(el.getAttribute('datetime'));
    if (isNaN(when)) return;
    const isToday = when.toDateString() === new Date().toDateString();
    el.textContent = isToday
        ? when.toLocaleTimeString('en-US', { hour: 'numeric', minute: '2-digit' })
        : when.toLocaleDateString('en-US', { month: 'short', day: 'numeric' });
});

const undoToast = document.getElementById('undoToast');
if (undoToast) {
    document.body.classList.add('has-toast');
    setTimeout(function() {
        undoToast.classList.add('hidden');
        document.body.classList.remove('has-toast');
    }, 8000);
}

// Compose sheet
const composeSheet = document.getElementById('composeSheet');
const composeOverlay = document.getElementById('composeOverlay');
const composeForm = document.getElementById('composeForm');
const composeWhen = document.getElementById('composeWhen');
const composeSentAt = document.getElementById('sent_at');
const composeSender = document.getElementById('composeSender');
const composePicture = document.getElementById('composePicture');
const composePictureLabel = document.getElementById('composePictureLabel');
const composePictureRemove = document.getElementById('composePictureRemove');
const composeAvatarLetter = document.getElementById('composeAvatarLetter');
const composeAvatarImg = document.getElementById('composeAvatarImg');
const composeRemovePicture = document.getElementById('composeRemovePicture');
const composeTitle = document.getElementById('composeTitle');
const composeSubmit = document.getElementById('composeSubmit');
const composeSubject = document.getElementById('composeSubject');
const composeDescription = document.getElementById('composeDescription');
const composeUnread = document.getElementById('composeUnread');
const composeShowDescription = document.getElementById('composeShowDescription');
let sheetMode = composeSheet.dataset.mode;
let savedAvatar = composeSheet.dataset.savedAvatar || '';  // the edited mail's current picture
let previewUrl = null;

function toLocalInputValue(date) {
    const pad = n => String(n).padStart(2, '0');
    return `${date.getFullYear()}-${pad(date.getMonth() + 1)}-${pad(date.getDate())}T${pad(date.getHours())}:${pad(date.getMinutes())}`;
}

function setComposeSheet(open) {
    composeSheet.classList.toggle('open', open);
    composeOverlay.classList.toggle('open', open);
    composeSheet.setAttribute('aria-hidden', String(!open));
    document.body.classList.toggle('no-scroll', open);
    if (open) {
        if (!composeWhen.value) composeWhen.value = toLocalInputValue(new Date());
        setTimeout(() => composeSender.focus(), 300);
    }
}

function updateAvatarLetter() {
    const first = composeSender.value.match(/[\p{L}\p{N}]/u);
    composeAvatarLetter.textContent = first ? first[0].toUpperCase() : '?';
}

function showAvatarImage(src) {
    composeAvatarImg.src = src;
    composeAvatarImg.hidden = false;
    composeAvatarLetter.hidden = true;
    composePictureRemove.hidden = false;
    composePictureLabel.textContent = 'Change picture';
}

function clearPicture() {
    if (previewUrl) URL.revokeObjectURL(previewUrl);
    previewUrl = null;
    composePicture.value = '';
    composeAvatarImg.hidden = true;
    composeAvatarImg.removeAttribute('src');
    composeAvatarLetter.hidden = false;
    composePictureRemove.hidden = true;
    composePictureLabel.textContent = 'Add picture';
}

function setSheetMode(mode, action) {
    sheetMode = mode;
    composeForm.action = action;
    composeTitle.textContent = mode === 'edit' ? 'Edit mail' : 'New email';
    composeSubmit.textContent = mode === 'edit' ? 'Save' : 'Send';
    composeForm.querySelectorAll('.compose-error').forEach(el => el.remove());
    clearPicture();
    composeRemovePicture.checked = false;
    savedAvatar = '';
}

// New email: start from a blank form if the sheet was last used for editing.
function openComposeSheet() {
    if (sheetMode !== 'compose') {
        setSheetMode('compose', composeSheet.dataset.composeAction);
        composeSender.value = '';
        composeSubject.value = '';
        composeDescription.value = '';
        composeWhen.value = '';
        composeUnread.checked = false;
        composeShowDescription.checked = false;
        updateAvatarLetter();
    }
    setComposeSheet(true);
}

function openEditSheet(item) {
    const d = item.dataset;
    setSheetMode('edit', d.editUrl);
    composeSender.value = d.sender;
    composeSubject.value = d.subject;
    composeDescription.value = d.description;
    const sent = new Date(d.sentAt);
    composeWhen.value = isNaN(sent) ? '' : toLocalInputValue(sent);
    composeUnread.checked = d.unread === '1';
    composeShowDescription.checked = d.showDescription === '1';
    updateAvatarLetter();
    savedAvatar = d.avatar;
    if (savedAvatar) showAvatarImage(savedAvatar);
    clearSelection();
    setComposeSheet(true);
}

document.getElementById('floatingCompose').addEventListener('click', openComposeSheet);
document.getElementById('composeClose').addEventListener('click', () => setComposeSheet(false));
composeOverlay.addEventListener('click', () => setComposeSheet(false));
composeSender.addEventListener('input', updateAvatarLetter);
composePictureRemove.addEventListener('click', function() {
    clearPicture();
    // When editing, removing also drops the picture the mail already has.
    composeRemovePicture.checked = sheetMode === 'edit';
});

composePicture.addEventListener('change', function() {
    const file = this.files[0];
    if (!file) {
        clearPicture();
        if (savedAvatar && !composeRemovePicture.checked) showAvatarImage(savedAvatar);
        return;
    }
    if (previewUrl) URL.revokeObjectURL(previewUrl);
    previewUrl = URL.createObjectURL(file);
    showAvatarImage(previewUrl);
});

composeForm.addEventListener('submit', function() {
    const picked = composeWhen.value ? new Date(composeWhen.value) : null;
    composeSentAt.value = picked && !isNaN(picked) ? picked.toISOString() : '';
});

if (composeSentAt.value) {
    const previous = new Date(composeSentAt.value);
    if (!isNaN(previous)) composeWhen.value = toLocalInputValue(previous);
}
updateAvatarLetter();
if (composeSheet.dataset.openOnLoad === 'true') setComposeSheet(true);

// Search input focus
searchInput.addEventListener('focus', function() {
    console.log('Search focused');
});

searchInput.addEventListener('blur', function() {
    console.log('Search blurred');
});

// Compose button click
composeBtn.addEventListener('click', function() {
    console.log('Compose clicked');
    // Add your compose logic here
});

const floatingCompose = document.getElementById('floatingCompose');
window.addEventListener('scroll', function() {
    floatingCompose.classList.toggle('collapsed', window.scrollY > 0);
}, { passive: true });

// Search on Enter
searchInput.addEventListener('keydown', function(e) {
    if (e.key === 'Enter') {
        console.log('Searching for:', this.value);
        // Add your search logic here
    }
});

