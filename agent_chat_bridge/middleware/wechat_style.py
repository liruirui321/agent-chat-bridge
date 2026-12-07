"""Plain-text chat formatting and optional sticker/meme tag extraction."""
from __future__ import annotations
import json
from pathlib import Path
import re

_MEME_TAG_RE = re.compile(r'\[(?:meme|sticker|表情包?|梗图)\s*[:：]\s*([^\]\r\n]+?)\s*\]', re.IGNORECASE)
_IMAGE_SUFFIXES = frozenset({'.png', '.jpg', '.jpeg', '.webp'})


def sanitize_plain_text(text: str) -> str:
    """Strip Markdown syntax so chat replies read cleanly on messaging platforms."""
    if not isinstance(text, str):
        return ''
    out = text.replace('\r\n', '\n').replace('\r', '\n')
    out = re.sub(r'```[^\n`]*\n(.*?)```', lambda m: m.group(1).rstrip('\n'), out, flags=re.DOTALL)
    out = re.sub(r'```([^`\n]+)```', r'\1', out)

    def _replace_link(match: re.Match) -> str:
        label = match.group(1).strip()
        url = match.group(2).strip()
        return url if (not label or label == url) else f'{label} ({url})'

    out = re.sub(r'!?\[([^\]]+)\]\((https?://[^)\s]+)\)', _replace_link, out)
    out = re.sub(r'^[ \t]*#{1,6}[ \t]+', '', out, flags=re.MULTILINE)
    out = re.sub(r'^[ \t]*>[ \t]?', '', out, flags=re.MULTILINE)
    out = re.sub(r'^[ \t]*[-*+][ \t]+', '', out, flags=re.MULTILINE)
    out = re.sub(r'\*\*([^*\n]+?)\*\*', r'\1', out)
    out = re.sub(r'(?<!\w)__([^_\n]+?)__(?!\w)', r'\1', out)
    out = re.sub(r'(?<!\*)\*([^\s*](?:[^*\n]*?[^\s*])?)\*(?!\*)', r'\1', out)
    out = re.sub(r'~~([^~\n]+?)~~', r'\1', out)
    out = re.sub(r'`([^`\n]+)`', r'\1', out)
    out = re.sub(r'\n{3,}', '\n\n', out)
    return out.strip()


def extract_meme_tag(text: str, *, allowed_labels: set[str] | None = None) -> tuple[str, str]:
    """Strip `[meme:label]` tags from text and return `(clean_text, selected_tag)`."""
    if not isinstance(text, str) or not text:
        return '', ''
    selected = ''
    for match in _MEME_TAG_RE.finditer(text):
        cand = match.group(1).strip()
        if not cand:
            continue
        if allowed_labels is None or cand in allowed_labels:
            selected = cand
    cleaned = _MEME_TAG_RE.sub('', text)
    cleaned = re.sub(r'\n{3,}', '\n\n', cleaned).strip()
    return cleaned, selected


class MemeCatalog:
    """Optional directory-backed meme/sticker label catalog."""

    def __init__(self, directory: str | Path | None = None):
        self.labels: list[str] = []
        self.files: dict[str, Path] = {}
        if not directory:
            return
        root = Path(directory)
        if not root.is_dir():
            return
        manifest = root / 'manifest.json'
        if manifest.is_file() and not manifest.is_symlink():
            try:
                entries = json.loads(manifest.read_text(encoding='utf-8'))
            except (OSError, ValueError):
                entries = []
            if isinstance(entries, list):
                for item in entries:
                    if not isinstance(item, dict):
                        continue
                    tag = str(item.get('tag') or '').strip()
                    fname = str(item.get('file') or '').strip()
                    if tag and fname and (root / fname).is_file():
                        self.labels.append(tag)
                        self.files[tag] = root / fname
        for p in sorted(root.iterdir()):
            if p.is_file() and p.suffix.lower() in _IMAGE_SUFFIXES:
                tag = p.stem.strip()
                if tag and tag not in self.files:
                    self.labels.append(tag)
                    self.files[tag] = p
