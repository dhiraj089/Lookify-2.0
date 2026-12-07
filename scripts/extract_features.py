"""
Lookify - ResNet50 Visual Feature Extraction Script
===================================================
Rebuilds `features.pkl` and `filenames.pkl` from the Kaggle Fashion Product Images
dataset using the exact architecture expected by `app.py`:
  - Pretrained ResNet50 (weights="imagenet", include_top=False, input_shape=(224, 224, 3))
  - GlobalMaxPool2D() -> 2048-dim embeddings
  - L2-normalized feature vectors

Usage:
    python scripts/extract_features.py
    python scripts/extract_features.py --images-dir fashion-dataset/images --batch-size 64
"""

import argparse
import os
import pickle as pkl
import sys
import numpy as np
from numpy.linalg import norm


def build_model():
    import tensorflow as tf
    from tensorflow.keras.applications.resnet50 import ResNet50
    from tensorflow.keras.layers import GlobalMaxPool2D

    base = ResNet50(weights="imagenet", include_top=False, input_shape=(224, 224, 3))
    model = tf.keras.Sequential([base, GlobalMaxPool2D()])
    model.trainable = False
    return model


def find_images_dir(project_root: str, explicit_dir: str | None) -> str:
    if explicit_dir:
        candidate = explicit_dir if os.path.isabs(explicit_dir) else os.path.join(project_root, explicit_dir)
        if os.path.isdir(candidate):
            return candidate
        raise FileNotFoundError(f"Specified images directory does not exist: {candidate}")

    for rel in (os.path.join("fashion-dataset", "images"), "images"):
        candidate = os.path.join(project_root, rel)
        if os.path.isdir(candidate):
            return candidate

    raise FileNotFoundError(
        "Could not find dataset images directory. Expected 'fashion-dataset/images' or 'images' "
        f"inside {project_root}."
    )


def main():
    parser = argparse.ArgumentParser(description="Extract ResNet50 embeddings for Lookify.")
    parser.add_argument("--images-dir", default=None, help="Path to images directory (default: auto-detect)")
    parser.add_argument("--batch-size", type=int, default=64, help="Inference batch size (default: 64)")
    parser.add_argument("--limit", type=int, default=0, help="Optional max number of images to process (0 = all)")
    args = parser.parse_args()

    project_root = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
    images_dir = find_images_dir(project_root, args.images_dir)

    valid_ext = (".jpg", ".jpeg", ".png")
    image_files = sorted(
        f for f in os.listdir(images_dir)
        if f.lower().endswith(valid_ext)
    )
    if args.limit > 0:
        image_files = image_files[: args.limit]

    if not image_files:
        print(f"ERROR: No image files (.jpg/.jpeg/.png) found in {images_dir}", file=sys.stderr)
        sys.exit(1)

    print(f"Found {len(image_files)} images in {images_dir}")
    print("Loading ResNet50 (ImageNet) + GlobalMaxPool2D model...")
    from tensorflow.keras.applications.resnet50 import preprocess_input
    from tensorflow.keras.preprocessing import image as keras_image

    model = build_model()

    rel_dir = os.path.relpath(images_dir, project_root)
    features_list = []
    filenames_list = []
    skipped = 0

    batch_arrays = []
    batch_names = []

    def flush_batch():
        if not batch_arrays:
            return
        arr = preprocess_input(np.asarray(batch_arrays, dtype=np.float32))
        preds = model.predict(arr, verbose=0)
        norms = norm(preds, axis=1, keepdims=True)
        norms[norms == 0] = 1.0
        normalized = preds / norms
        features_list.append(normalized)
        filenames_list.extend(batch_names)
        batch_arrays.clear()
        batch_names.clear()

    for idx, fname in enumerate(image_files, start=1):
        full_path = os.path.join(images_dir, fname)
        try:
            img = keras_image.load_img(full_path, target_size=(224, 224))
            batch_arrays.append(keras_image.img_to_array(img))
            batch_names.append(os.path.join(rel_dir, fname))
        except Exception as exc:
            skipped += 1
            print(f"[WARN] Skipping unreadable image {fname}: {exc}")

        if len(batch_arrays) >= args.batch_size:
            flush_batch()
            if idx % (args.batch_size * 10) == 0 or idx == len(image_files):
                print(f"Processed {idx}/{len(image_files)} images (skipped: {skipped})...")

    flush_batch()

    if not features_list:
        print("ERROR: No valid images could be processed.", file=sys.stderr)
        sys.exit(1)

    features = np.vstack(features_list)
    filenames = np.array(filenames_list)

    features_path = os.path.join(project_root, "features.pkl")
    filenames_path = os.path.join(project_root, "filenames.pkl")

    with open(features_path, "wb") as f:
        pkl.dump(features, f)
    with open(filenames_path, "wb") as f:
        pkl.dump(filenames, f)

    print(f"Saved {features.shape} embeddings to {features_path}")
    print(f"Saved {len(filenames)} filenames to {filenames_path}")
    if skipped:
        print(f"Skipped {skipped} unreadable images.")


if __name__ == "__main__":
    main()
