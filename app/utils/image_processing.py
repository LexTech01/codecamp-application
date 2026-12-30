"""Small, safe image processing helpers for admin uploaded content."""
import logging
import os

logger = logging.getLogger(__name__)


def save_uploaded_image(upload, folder, filename, max_dimension=1800, quality=82):
    """Save an uploaded image as an optimized WebP when possible.

    Animated images stay in their original format. If decoding or conversion
    fails, the original upload is saved so admin uploads remain available.
    Returns the saved filename, which may have a .webp extension.
    """
    os.makedirs(folder, exist_ok=True)
    source_name = os.path.basename(filename)
    original_path = os.path.join(folder, source_name)

    upload.stream.seek(0)
    try:
        from PIL import Image, ImageOps

        with Image.open(upload.stream) as image:
            if getattr(image, "is_animated", False):
                upload.stream.seek(0)
                upload.save(original_path)
                return source_name

            image = ImageOps.exif_transpose(image)
            image.thumbnail(
                (max_dimension, max_dimension),
                getattr(Image, "Resampling", Image).LANCZOS,
            )
            if image.mode not in ("RGB", "RGBA"):
                image = image.convert("RGBA" if "A" in image.getbands() else "RGB")

            optimized_name = os.path.splitext(source_name)[0] + ".webp"
            optimized_path = os.path.join(folder, optimized_name)
            image.save(
                optimized_path,
                format="WEBP",
                quality=quality,
                method=6,
            )
            return optimized_name
    except Exception:
        logger.exception("Could not optimize uploaded image %s, saving original", source_name)
        upload.stream.seek(0)
        upload.save(original_path)
        return source_name
