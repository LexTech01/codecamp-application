"use strict";

document.querySelectorAll("[data-image-preview]").forEach((container) => {
  const input = container.querySelector('input[type="file"]');
  const output = container.querySelector("[data-image-preview-output]");
  const image = container.querySelector("[data-image-preview-image]");
  const name = container.querySelector("[data-image-preview-name]");

  if (!input || !output || !image || !name) {
    throw new Error("Image preview markup is incomplete.");
  }

  let reader = null;
  let previewVersion = 0;

  const clearPreview = () => {
    previewVersion += 1;

    if (reader && reader.readyState === FileReader.LOADING) {
      reader.abort();
    }
    reader = null;

    image.removeAttribute("src");
    image.removeAttribute("data-preview-version");
    image.hidden = true;
    name.textContent = "";
    output.hidden = true;
    return previewVersion;
  };

  const showPreviewUnavailable = (version) => {
    if (version !== previewVersion) return;

    image.removeAttribute("src");
    image.removeAttribute("data-preview-version");
    image.hidden = true;
    name.textContent = "Preview unavailable. Choose a valid image file.";
    output.hidden = false;
  };

  input.addEventListener("change", () => {
    const version = clearPreview();

    const file = input.files && input.files[0];
    if (!file) return;

    const fileReader = new FileReader();
    reader = fileReader;

    fileReader.addEventListener("load", () => {
      if (reader !== fileReader) return;
      reader = null;

      if (typeof fileReader.result !== "string") {
        showPreviewUnavailable(version);
        return;
      }

      image.dataset.previewVersion = String(version);
      image.src = fileReader.result;
      image.hidden = false;
      name.textContent = file.name;
      output.hidden = false;
    });

    fileReader.addEventListener("error", () => {
      if (reader !== fileReader) return;
      reader = null;
      showPreviewUnavailable(version);
    });

    fileReader.readAsDataURL(file);
  });

  image.addEventListener("error", () => {
    const version = Number(image.dataset.previewVersion);
    showPreviewUnavailable(version);
  });

  window.addEventListener("pagehide", clearPreview, { once: true });
});
