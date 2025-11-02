// This script is for UI animations on the login page.
// The actual form submission is handled by the browser and Flask.

// Single DOM-ready handler: handle UI, OAuth, file uploads, voice, and theme toggle
document.addEventListener('DOMContentLoaded', () => {
    // Floating label logic (login/register pages)
    const inputs = document.querySelectorAll('.input-wrapper input');
    inputs.forEach(input => {
        const label = input.nextElementSibling;
        if (input.value && input.value.trim() !== '') {
            if (label) label.classList.add('active');
        }
        input.addEventListener('focus', () => { if (label) label.classList.add('active'); });
        input.addEventListener('blur', () => { if (input.value.trim() === '' && label) label.classList.remove('active'); });
    });

    // Entrance animation for login card
    const loginCard = document.querySelector('.login-card');
    if (loginCard) {
        loginCard.style.opacity = '0';
        loginCard.style.transform = 'translateY(30px)';
        setTimeout(() => {
            loginCard.style.transition = 'all 0.8s cubic-bezier(0.4, 0, 0.2, 1)';
            loginCard.style.opacity = '1';
            loginCard.style.transform = 'translateY(0)';
        }, 100);
    }

    // OAuth wiring for Google button
    const googleBtn = document.querySelector('.social-btn.google-btn');
    if (googleBtn) googleBtn.addEventListener('click', () => { window.location.href = '/oauth/google'; });

    // File input auto-submit wiring (for chat file uploads)
    const fileInput = document.getElementById('file-input');
    if (fileInput) {
        fileInput.addEventListener('change', () => {
            console.log('File selected:', fileInput.files[0]);
            const form = fileInput.closest('form');
            if (form) form.submit();
        });
    }

    // Theme toggle: persist theme in localStorage and set data-theme attribute
    const themeToggle = document.getElementById('theme-toggle');
    const applyTheme = (theme) => {
        document.documentElement.setAttribute('data-theme', theme);
        try { localStorage.setItem('istvon-theme', theme); } catch (e) { /* ignore */ }
    };
    // Initialize theme from localStorage (defaults to dark)
    const savedTheme = (() => { try { return localStorage.getItem('istvon-theme'); } catch { return null; } })();
    applyTheme(savedTheme || 'dark');
    if (themeToggle) themeToggle.addEventListener('click', () => {
        const current = document.documentElement.getAttribute('data-theme') || 'light';
        const next = current === 'dark' ? 'light' : 'dark';
        applyTheme(next);
    });

    // Voice recording for prompt input (used on chat page)
    const voiceBtn = document.getElementById('voice-btn');
    if (voiceBtn) {
        let mediaRecorder = null;
        let audioChunks = [];
        const micStatus = document.getElementById('mic-status');

        const isMediaRecorderSupported = () => typeof window.MediaRecorder !== 'undefined';

        const getSupportedMime = () => {
            const candidates = ['audio/webm;codecs=opus', 'audio/webm', 'audio/ogg;codecs=opus', 'audio/wav'];
            for (const c of candidates) {
                try { if (window.MediaRecorder && window.MediaRecorder.isTypeSupported && window.MediaRecorder.isTypeSupported(c)) return c; } catch (e) {}
            }
            return '';
        };

        voiceBtn.addEventListener('click', async () => {
            if (!isMediaRecorderSupported()) {
                alert('Your browser does not support MediaRecorder. Try Chrome or Firefox on desktop.');
                return;
            }

            if (!mediaRecorder || mediaRecorder.state === 'inactive') {
                try {
                    const stream = await navigator.mediaDevices.getUserMedia({ audio: true });
                    if (micStatus) micStatus.textContent = 'Recording...';
                    const mime = getSupportedMime();
                    const options = mime ? { mimeType: mime } : undefined;
                    mediaRecorder = new MediaRecorder(stream, options);
                    audioChunks = [];
                    mediaRecorder.ondataavailable = e => { if (e.data && e.data.size > 0) audioChunks.push(e.data); };
                    mediaRecorder.onstop = async () => {
                        if (micStatus) micStatus.textContent = 'Uploading...';
                        const blobType = audioChunks.length>0 ? audioChunks[0].type || 'audio/webm' : 'audio/webm';
                        const ext = blobType.includes('wav') ? 'wav' : (blobType.includes('ogg') ? 'ogg' : 'webm');
                        const blob = new Blob(audioChunks, { type: blobType });
                        audioChunks = [];
                        const form = new FormData();
                        form.append('audio', blob, `recording.${ext}`);
                        try {
                            const resp = await fetch('/upload-audio', { method: 'POST', body: form });
                            if (resp.ok) {
                                const data = await resp.json();
                                const textarea = document.getElementById('prompt-textarea');
                                if (textarea && data.transcript) textarea.value = data.transcript;
                                if (micStatus) micStatus.textContent = 'Ready';
                            } else {
                                console.error('Audio upload failed', resp.statusText);
                                if (micStatus) micStatus.textContent = 'Upload failed';
                            }
                        } catch (err) {
                            console.error('Audio upload error', err);
                            if (micStatus) micStatus.textContent = 'Upload error';
                        }
                        // Stop all tracks to release the mic
                        stream.getTracks().forEach(t => t.stop());
                        voiceBtn.classList.remove('recording');
                    };
                    mediaRecorder.start();
                    voiceBtn.classList.add('recording');
                    // Auto-stop after 6 seconds
                    setTimeout(() => { if (mediaRecorder && mediaRecorder.state === 'recording') mediaRecorder.stop(); }, 6000);
                } catch (err) {
                    console.error('Microphone access denied or error', err);
                    if (micStatus) micStatus.textContent = 'Mic access denied';
                }
            } else if (mediaRecorder.state === 'recording') {
                mediaRecorder.stop();
                voiceBtn.classList.remove('recording');
            }
        });
    }
});