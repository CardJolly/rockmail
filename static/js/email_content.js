// "Edit email" sheet on the mail page, opened from the three dots in the top toolbar.
(function() {
    const sheet = document.getElementById('contentSheet');
    if (!sheet) return;

    const overlay = document.getElementById('contentOverlay');
    const form = document.getElementById('contentForm');
    const ticketList = document.getElementById('ticketList');
    const ticketAdd = document.getElementById('ticketAdd');
    const ticketLimit = document.getElementById('ticketLimit');
    const ticketTemplate = document.getElementById('ticketTemplate');
    const maxTickets = Number(sheet.dataset.maxTickets);
    const DEFAULT_TICKET_TITLE = 'Lower Bowl Seating, Seated Tickets';

    function setSheet(open) {
        sheet.classList.toggle('open', open);
        overlay.classList.toggle('open', open);
        sheet.setAttribute('aria-hidden', String(!open));
        document.body.classList.toggle('no-scroll', open);
    }

    document.getElementById('contentOpen').addEventListener('click', () => setSheet(true));
    document.getElementById('contentClose').addEventListener('click', () => setSheet(false));
    overlay.addEventListener('click', () => setSheet(false));
    document.addEventListener('keydown', e => { if (e.key === 'Escape') setSheet(false); });

    // Tickets: keep names as tickets-0-..., tickets-1-... in order, so the server reads them in that order.
    function tickets() {
        return Array.from(ticketList.querySelectorAll('[data-ticket]'));
    }

    function renumber() {
        const all = tickets();
        all.forEach(function(ticket, i) {
            ticket.querySelector('[data-ticket-number]').textContent = i + 1;
            ticket.querySelectorAll('[name^="tickets-"]').forEach(function(input) {
                const rest = input.name.replace(/^tickets-[^-]+-/, '');
                input.name = input.id = `tickets-${i}-${rest}`;
            });
            ticket.querySelectorAll('label[for^="tickets-"]').forEach(function(label) {
                label.htmlFor = label.htmlFor.replace(/^tickets-[^-]+-/, `tickets-${i}-`);
            });
            // There is always at least one ticket.
            ticket.querySelector('[data-ticket-remove]').hidden = all.length === 1;
        });
        const full = all.length >= maxTickets;
        ticketAdd.hidden = full;
        ticketLimit.textContent = full ? `That's the most: ${maxTickets} tickets.` : `Up to ${maxTickets} tickets.`;
    }

    ticketAdd.addEventListener('click', function() {
        if (tickets().length >= maxTickets) return;
        const fragment = ticketTemplate.content.cloneNode(true);
        fragment.querySelectorAll('.compose-error').forEach(el => el.remove());
        fragment.querySelectorAll('input').forEach(function(input) {
            input.value = input.name.endsWith('-title') ? DEFAULT_TICKET_TITLE : '';
        });
        ticketList.appendChild(fragment);
        renumber();
        const added = tickets().pop();
        added.querySelector('input[name$="-section"]').focus();
    });

    ticketList.addEventListener('click', function(e) {
        const remove = e.target.closest('[data-ticket-remove]');
        if (!remove || tickets().length === 1) return;
        remove.closest('[data-ticket]').remove();
        renumber();
    });

    // Event photo: preview a picked photo, or go back to the default one.
    const photoInput = document.getElementById('eventPhoto');
    const photoImg = document.getElementById('eventPhotoImg');
    const photoRemove = document.getElementById('eventPhotoRemove');
    const removeFlag = document.getElementById('eventPhotoRemoveFlag');
    const photoEmpty = document.getElementById('eventPhotoEmpty');
    const photoLabel = document.getElementById('eventPhotoLabel');
    const savedPhoto = sheet.dataset.savedPhoto;
    let previewUrl = null;

    // src empty = no photo.
    function showPhoto(src) {
        if (src) photoImg.src = src;
        else photoImg.removeAttribute('src');
        photoImg.hidden = !src;
        photoEmpty.hidden = !!src;
        photoRemove.hidden = !src;
        photoLabel.textContent = src ? 'Change photo' : 'Add photo';
    }

    photoInput.addEventListener('change', function() {
        if (previewUrl) URL.revokeObjectURL(previewUrl);
        previewUrl = null;
        const file = this.files[0];
        if (file) {
            previewUrl = URL.createObjectURL(file);
            removeFlag.checked = false;
            showPhoto(previewUrl);
        } else if (savedPhoto && !removeFlag.checked) {
            showPhoto(savedPhoto);
        } else {
            showPhoto('');
        }
    });

    photoRemove.addEventListener('click', function() {
        if (previewUrl) URL.revokeObjectURL(previewUrl);
        previewUrl = null;
        photoInput.value = '';
        removeFlag.checked = true;
        showPhoto('');
    });

    form.addEventListener('submit', renumber);

    renumber();
    if (sheet.dataset.openOnLoad === 'true') setSheet(true);
})();
