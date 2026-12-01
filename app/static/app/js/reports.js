const form = document.getElementById('report-form');
if (form) {
  const preset = form.elements.preset;
  const custom = [form.elements.start, form.elements.end];
  const sync = () => custom.forEach((el) => { el.disabled = preset.value !== 'custom'; });
  sync();
  preset.addEventListener('change', () => {
    sync();
    if (preset.value !== 'custom') form.submit();
  });
}
// The Android app's WebView ignores window.print(); the app offers its own bridge (MainActivity.java).
const printPage = () => (window.AndroidApp && window.AndroidApp.print ? window.AndroidApp.print(document.title) : window.print());
document.querySelectorAll('[data-print]').forEach((button) => button.addEventListener('click', printPage));
