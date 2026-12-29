const button = document.querySelector('#evidence-toggle');
const image = document.querySelector('#evidence-image');
const caption = document.querySelector('#evidence-caption');
button.hidden = false;
button.addEventListener('click', () => {
  const annotated = button.getAttribute('aria-pressed') !== 'true';
  image.src = annotated ? 'assets/step_05_after_annotated.png' : 'assets/step_05_after_raw.png';
  image.alt = annotated
    ? 'Simulated demo final state: numbered red boxes mark interactive elements; an $80 subtotal retains a stale $36 discount and displays a $44 total.'
    : 'Raw screenshot from the simulated demo: the remaining $80 keyboard has a stale $36 discount and incorrect $44 total.';
  button.setAttribute('aria-pressed', String(annotated));
  button.textContent = annotated ? 'Show raw screenshot' : 'Show annotated screenshot';
  caption.textContent = annotated
    ? 'Annotated evidence from the recorded simulated run. The model would select a numbered element; the browser resolves it to a CSS selector.'
    : 'Raw browser evidence from the same simulated run. Correct total: $64. Displayed total: $44.';
});
