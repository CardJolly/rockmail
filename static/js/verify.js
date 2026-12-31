const resendBtn = document.getElementById('resendBtn');
let remaining = parseInt(resendBtn.dataset.cooldown, 10) || 0;

function updateResend() {
    if (remaining > 0) {
        resendBtn.disabled = true;
        resendBtn.textContent = `Resend code in ${remaining}s`;
        remaining -= 1;
        setTimeout(updateResend, 1000);
    } else {
        resendBtn.disabled = false;
        resendBtn.textContent = 'Resend code';
    }
}

updateResend();
