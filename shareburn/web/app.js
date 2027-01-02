"use strict";

for (const button of document.querySelectorAll("[data-copy]")) {
  if (!navigator.clipboard) break;
  const label = button.textContent;
  button.hidden = false;
  button.addEventListener("click", async () => {
    try {
      await navigator.clipboard.writeText(document.getElementById(button.dataset.copy).textContent);
      button.textContent = "Copied";
    } catch {
      button.textContent = "Copy failed. Select the text instead.";
    }
    setTimeout(() => { button.textContent = label; }, 2000);
  });
}

// A double click on "Reveal and destroy" would replace the text with an error.
for (const form of document.forms) {
  form.addEventListener("submit", () => { form.querySelector("button").disabled = true; });
}
addEventListener("pageshow", () => {
  for (const form of document.forms) form.querySelector("button").disabled = false;
});
