"""Inline previews for already-authorized evidence. No external URLs or raw file responses."""
from dataclasses import dataclass
from hashlib import sha256
from io import BytesIO
import re

from fastapi import HTTPException
from PIL import Image, ImageOps

from ..ai_platform.data_safety import redact
from ..models import FeaturePrdImage, FeaturePrdRevision, FeatureSpec
from . import archive_knowledge as archive, feature_prd, object_storage, prd_publication

_MAX_BYTES = 32 * 1024**2


@dataclass
class Picture:
    ref: str
    alt: str
    resource: archive.ArchiveAsset | FeaturePrdImage

    def public(self, pid, learn, key):
        url = f"/api/enterprise/product-citations/{pid}/images/{key}"
        return dict(ref=self.ref, alt=redact(self.alt)[:120], url=url + ("?learn=true" if learn else ""))


def _id(*values):
    # A routing identifier, never an access token. Rebuild it from the current document on each GET.
    return sha256(repr(values).encode()).hexdigest()[:32]


def _display_ref(key):
    # 语雀文件名常含长串数字。先替换为只含字母的同版标识，避免正文脱敏打断图片定位。
    return "citation-media/" + key.translate(str.maketrans("0123456789", "ghijklmnop"))


def _markup(body, render):
    """Image examples in code spans, fences and Mermaid sources are not attachments."""
    if "`" not in body and "~~~" not in body:
        return render(body)
    lines, fence = [], ""
    for line in body.splitlines(keepends=True):
        if start := re.match(r"^\s*(`{3,}|~{3,})", line):
            if not fence:
                fence = start[1]
            elif line.strip() == fence:
                fence = ""
        elif not fence:
            parts = re.split(r"(`+[^`\n]*`+)", line)
            line = "".join(render(s) if i % 2 == 0 else s for i, s in enumerate(parts))
        lines.append(line)
    return "".join(lines)


def _archive_images(doc, approved, scope, target, *, excerpt=None):
    pictures, seen = {}, {}

    def collect(match):
        raw = match[match.lastindex].strip()
        # An export can append sizing or tracking parameters. They are not part of the local filename.
        ref = re.split(r"[?#]", raw, maxsplit=1)[0]
        if not ref or ref.startswith(("/", "{{", "kone/v1/")) or len(ref) > 512:
            return match[0]
        # Loading one picture must not stat hundreds of unrelated files in the same document.
        prefix = _id(scope, doc.id, ref)[:16]
        if target and not target.startswith(prefix):
            return match[0]
        try:
            asset = archive.archive_asset(doc, ref)
        except (HTTPException, OSError, KeyError, TypeError, AttributeError):
            return match[0]
        if (not isinstance(asset.size, int) or not 0 < asset.size <= _MAX_BYTES
                or (asset.key is not None and not str(asset.key).startswith("kone/v1/asset/"))):
            return match[0]
        if ref not in seen:
            key = prefix + _id(asset.key, asset.size, asset.mtime_ns)[:16]
            seen[ref] = _display_ref(key)
            alt = match[1].strip() if match.lastindex == 2 else ""
            pictures[key] = Picture(seen[ref], alt, asset)
        # Replace only the destination, even when the filename also occurs in the caption.
        start, end = match.span(match.lastindex)
        return match[0][:start - match.start()] + seen[ref] + match[0][end - match.start():]

    # Only actual document markup may name a file. Exclude notes added by reviewers or OCR.
    def render(text):
        text = archive._MD_IMG_REF_RE.sub(collect, text)
        return re.sub(r"""(?<!\\)<img\b[^>\n]*?\ssrc\s*=\s*["']([^"']+)["']""", collect, text, flags=re.I)

    if excerpt is not None:
        return _markup(excerpt, render), pictures
    body = _markup(doc.body_text.strip(), render)
    return approved.replace(doc.body_text.strip(), body, 1), pictures


def _prd_images(db, source, scope):
    """Recover positions from the frozen review. Published captions alone cannot identify an image."""
    from .delivery_review import ReviewDocument

    feat = (db.query(FeatureSpec.id, FeatureSpec.library_id)
            .filter_by(library_id=source.library_id, promoted_source_id=source.id)
            .filter(FeatureSpec.status != "deprecated").first())
    if not feat or source.url != prd_publication.canonical(feat):
        return "", {}
    pub = prd_publication.latest_publication(db, feat.id)
    if not pub or (pub.source_id, pub.source_revision) != (source.id, source.revision):
        return "", {}
    review = db.get(ReviewDocument, (pub.review_id, feat.id))
    if not review or review.revision_id != pub.revision_id:
        return "", {}
    body = (db.query(FeaturePrdRevision.current_prd)
            .filter_by(feature_id=feat.id, id=pub.revision_id).scalar() or "").strip()
    refs = feature_prd.referenced_images(feat.library_id, feat.id, body)
    extra = review.snapshot.get("visual_evidence", "")
    approved = (feature_prd.for_ai(body) + "\n\n" + extra).strip()
    if not refs or sha256(f"{source.title}\n{approved}".encode()).hexdigest() != source.fingerprint:
        return "", {}
    images = {img.id: img for img in db.query(FeaturePrdImage).filter_by(feature_id=feat.id, attached=True)
              .filter(FeaturePrdImage.id.in_(refs))}
    pictures = {}

    def replace(match):
        internal = feature_prd._INTERNAL.fullmatch(match[2])
        if not internal:
            return match[0]
        img = images.get(internal[1])
        if (not img or match[2] != feature_prd._image_path(feat.id, feat.library_id, img.id)
                or (img.object_key and not img.object_key.startswith("kone/v1/prd/"))):
            return feature_prd.for_ai(match[0])
        key = _id(scope, feat.id, pub.revision_id, img.id, img.object_key)
        ref = _display_ref(key)
        pictures[key] = Picture(ref, match[1], img)
        return f"![{match[1]}]({ref})"

    # Never return the editor's original download URL. No preview paths go into the search index.
    display = feature_prd.for_ai(_markup(body, lambda line: feature_prd._IMAGE.sub(replace, line)))
    return (display + "\n\n" + extra).strip(), pictures


def collect(db, source, pid, learn, doc, approved, target=None):
    scope = (pid, learn, source.lock_version)
    if doc:
        return _archive_images(doc, approved, scope, target)
    if source.url.startswith("https://www.yuque.com/feature-spec/"):
        return _prd_images(db, source, scope)
    return "", {}


def preview(resource):
    """Decode the first frame only, remove metadata, and encode a bounded derivative."""
    try:
        formats = ("PNG", "JPEG", "WEBP", "BMP", "GIF")
        if isinstance(resource, FeaturePrdImage):
            data = object_storage.read(resource)
        else:
            with resource.open() as stream:
                data = stream.read(_MAX_BYTES + 1)
        if not data or len(data) > _MAX_BYTES:
            raise ValueError
        if isinstance(resource, archive.ArchiveAsset) and resource.name.lower().endswith(".svg"):
            from . import svg_preview
            # Never serve XML. The isolated rasterizer returns PNG, which is decoded and bounded again.
            data = svg_preview.render(data)
            formats = ("PNG",)
        with Image.open(BytesIO(data), formats=formats) as src:
            if src.width * src.height > 64_000_000:
                raise ValueError
            src.thumbnail((2048, 2048), Image.Resampling.LANCZOS)
            frame = ImageOps.exif_transpose(src).convert("RGBA")
            clean = Image.new("RGB", frame.size, "white")
            clean.paste(frame, mask=frame.getchannel("A"))
            output = BytesIO()
            # Use a different encoding even for tiny, metadata-free originals.
            if src.format == "JPEG":
                clean.save(output, format="PNG")
                return output.getvalue(), "image/png"
            clean.save(output, format="JPEG", quality=92, subsampling=0)
            return output.getvalue(), "image/jpeg"
    except (OSError, ValueError, SyntaxError, Image.DecompressionBombError):
        raise HTTPException(404, "配图暂不可用") from None
