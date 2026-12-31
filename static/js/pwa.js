// Installable app: registers the service worker and runs the sidebar's "Install app" button.
(function() {
    if ('serviceWorker' in navigator) {
        window.addEventListener('load', function() {
            navigator.serviceWorker.register('/sw.js', { scope: '/' }).catch(function() {});
        });
    }

    const button = document.getElementById('installApp');
    if (!button) return;
    const iosGuide = document.getElementById('iosInstall');

    const installed = window.matchMedia('(display-mode: standalone)').matches || navigator.standalone === true;
    const isIOS = /iphone|ipad|ipod/i.test(navigator.userAgent)
        || (navigator.platform === 'MacIntel' && navigator.maxTouchPoints > 1);
    let promptEvent = null;

    if (installed) return;

    // Android/desktop Chrome: the browser hands over its install prompt.
    window.addEventListener('beforeinstallprompt', function(e) {
        e.preventDefault();
        promptEvent = e;
        button.hidden = false;
    });
    window.addEventListener('appinstalled', function() {
        promptEvent = null;
        button.hidden = true;
    });

    // iPhone/iPad: no prompt exists, so show how to add it from Safari.
    if (isIOS) button.hidden = false;

    button.addEventListener('click', function() {
        if (promptEvent) {
            promptEvent.prompt();
            promptEvent.userChoice.finally(function() { promptEvent = null; });
        } else if (isIOS && iosGuide) {
            iosGuide.hidden = false;
        }
    });

    if (iosGuide) {
        const close = function() { iosGuide.hidden = true; };
        document.getElementById('iosInstallClose').addEventListener('click', close);
        iosGuide.addEventListener('click', function(e) { if (e.target === iosGuide) close(); });
    }
})();
