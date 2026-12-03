"""Private, bounded reuse of a work-study agreement between preview and signature."""
from collections import OrderedDict
from dataclasses import dataclass
import hashlib
import json
import shutil
from pathlib import Path
import tempfile
import threading
import time

import alternance_conventions


@dataclass(frozen=True)
class PreparedAgreement:
    files: dict
    word_name: str
    original_name: str
    signature_name: str
    fields: list

    def save_for_signature(self, root):
        # The signed dossier owns these copies even after the preview cache expires.
        Path(root).mkdir(parents=True, exist_ok=True)
        directory = Path(tempfile.mkdtemp(prefix="convention-", dir=root))
        try:
            for name, content in self.files.items():
                (directory / name).write_bytes(content)
        except OSError:
            shutil.rmtree(directory, ignore_errors=True)
            raise
        return (str(directory / self.word_name), str(directory / self.original_name),
                str(directory / self.signature_name), self.fields)


class AgreementCache:
    def __init__(self):
        self.entries = OrderedDict()
        self.lock = threading.Lock()
        self.converter = threading.Lock()

    def lookup(self, key):
        with self.lock:
            entry = self.entries.get(key)
            if entry is None:
                return None
            if entry[0] <= time.monotonic():
                del self.entries[key]
                return None
            self.entries.move_to_end(key)
            return entry[1]

    def get(self, key, build, cached_only, wait):
        result = self.lookup(key)
        if result is not None or cached_only:
            return result
        # The preview worker and the signature worker can arrive in either order.
        # Only one LibreOffice conversion runs, including across distinct dossiers.
        if not self.converter.acquire(blocking=wait):
            return None
        try:
            result = self.lookup(key)
            if result is None:
                result = build()
                with self.lock:
                    self.entries[key] = (time.monotonic() + 1800, result)
                    if len(self.entries) > 16:
                        self.entries.popitem(last=False)
            return result
        finally:
            self.converter.release()


def prepared(host, training, trainee, session_id, trainee_id, *, cached_only=False, wait=True):
    template = host._ssiap_document_template(training, trainee, "convention", host._aps_convention_template_path)
    replacements = host._aps_convention_replacements(training, trainee)
    # A worker's templates are immutable for its lifetime. Include source revisions
    # as well as the actual rendered values, not the trainee's unrelated updated_at.
    sources = []
    for path in (Path(template), Path(alternance_conventions.AFC_TEMPLATE)):
        stat = path.stat()
        sources.append((str(path), stat.st_mtime_ns, stat.st_size))
    inputs = (host._request_data_cache_key(False)[:2], host._current_partner_id(),
              session_id, trainee_id, sources, replacements)
    key = hashlib.sha256(json.dumps(inputs, sort_keys=True).encode()).hexdigest()

    def build():
        with tempfile.TemporaryDirectory(prefix="convention-preview-") as directory:
            word, original = host._generate_aps_convention_files(
                training, trainee, session_id, trainee_id, output_dir=directory, replacements=replacements)
            signature, fields = host._prepare_yousign_pdf_and_fields(original)
            paths = [Path(name) for name in (word, original, signature)]
            files = {path.name: path.read_bytes() for path in set(paths)}
            return PreparedAgreement(files, paths[0].name, paths[1].name, paths[2].name, fields)

    cache = host.app.extensions.get("alternance_convention_cache")
    if cache is None:
        cache = host.app.extensions.setdefault("alternance_convention_cache", AgreementCache())
    return cache.get(key, build, cached_only, wait)
