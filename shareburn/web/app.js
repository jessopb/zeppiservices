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

const submitButton = (form) => form.querySelector("button:not([type=button])");

const share = document.getElementById("share");
if (share) {
  const { text, file, password, generated } = share.elements;
  const remove = document.getElementById("remove");
  const generate = document.getElementById("generate");

  // A message is either text or a file, so a file switches the text box off.
  const update = () => {
    text.disabled = file.files.length > 0;
    remove.hidden = !text.disabled;
  };
  file.addEventListener("change", update);
  remove.addEventListener("click", () => { file.value = ""; update(); text.focus(); });
  addEventListener("pageshow", update);

  // Accept drops anywhere: a miss would make the browser open the file.
  const hasFile = (event) => event.dataTransfer.types.includes("Files");
  addEventListener("dragover", (event) => {
    if (!hasFile(event)) return;
    event.preventDefault();
    share.classList.add("dropping");
  });
  addEventListener("dragleave", (event) => {
    if (!event.relatedTarget) share.classList.remove("dropping");
  });
  addEventListener("drop", (event) => {
    if (!hasFile(event)) return;
    event.preventDefault();
    share.classList.remove("dropping");
    const one = new DataTransfer();
    one.items.add(event.dataTransfer.files[0]);
    file.files = one.files;
    update();
  });

  generate.hidden = false;
  generate.addEventListener("click", () => {
    password.value = generate.dataset.password;
    password.type = "text";
    generated.value = "1";
  });
  password.addEventListener("input", () => {
    password.type = "password";
    generated.value = "";
  });
  for (const hint of document.querySelectorAll(".js-only")) hint.classList.remove("js-only");
}

// A double click on "Reveal and destroy" would replace the text with an error.
for (const form of document.forms) {
  form.addEventListener("submit", () => { submitButton(form).disabled = true; });
}
addEventListener("pageshow", () => {
  for (const form of document.forms) submitButton(form).disabled = false;
});
