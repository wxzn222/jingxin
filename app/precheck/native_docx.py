"""Isolated, bounded Office/LibreOffice export; originals are never opened for writing."""
import hashlib
import json
import os
import shutil
import subprocess
import tempfile
import threading
import xml.etree.ElementTree as ET
import zipfile
from collections import Counter
from pathlib import Path

VERSION = 'native-docx-v1'
TIMEOUT = 45
_LOCK = threading.Lock()
_W = '{http://schemas.openxmlformats.org/wordprocessingml/2006/main}'


def _engines():
    engines = []
    bases = [Path(os.environ.get(k, default)) for k, default in (
        ('ProgramFiles', 'C:/Program Files'), ('ProgramFiles(x86)', 'C:/Program Files (x86)'))]
    lo = shutil.which('soffice.com') or shutil.which('soffice')
    if not lo:
        lo = next((str(p) for b in bases for p in [b / 'LibreOffice/program/soffice.com',
                  b / 'LibreOffice/program/soffice.exe'] if p.is_file()), None)
    if lo:
        engines.append(('libreoffice', lo))
    if os.name == 'nt':
        word = next((str(p) for b in bases for p in [b / 'Microsoft Office/root/Office16/WINWORD.EXE',
            b / 'Microsoft Office/Office16/WINWORD.EXE', b / 'Microsoft Office/Office15/WINWORD.EXE']
            if p.is_file()), None)
        if word:
            engines.append(('word', word))
    return engines


def cache_version():
    parts = [VERSION]
    for name, executable in _engines():
        try:
            s = Path(executable).stat()
            parts.append('%s:%s:%s:%s' % (name, executable, s.st_size, s.st_mtime_ns))
        except OSError:
            parts.append(name + ':' + executable)
    return '|'.join(parts)


def _normal(text):
    return ''.join(c.lower() for c in text if c.isalnum())


def validate(source, pdf_path):
    """Detect blank/truncated output; this is a loss check, not proof of layout identity."""
    import pymupdf
    warnings = []
    try:
        if Path(source).suffix.lower() == '.doc':
            with pymupdf.open(pdf_path) as pdf:
                if pdf.needs_pass or not len(pdf):
                    return {'status': 'failed', 'warnings': ['empty_or_locked_pdf']}
                if not any(page.get_text().strip() or page.get_images() or page.get_drawings() for page in pdf):
                    return {'status': 'failed', 'warnings': ['empty_pdf']}
                return {'status': 'partial', 'warnings': ['legacy_word_content_not_verified'], 'pages': len(pdf)}
        with zipfile.ZipFile(source) as archive:
            body = ET.fromstring(archive.read('word/document.xml'))
            source_text = _normal(''.join(t.text or '' for t in body.iter(_W + 't')))
            paragraphs = [_normal(''.join(t.text or '' for t in p.iter(_W + 't')))
                          for p in body.iter(_W + 'p')]
            # Unique used image references, excluding thumbnails and unused media.
            image_ids = {v for e in body.iter() for k, v in e.attrib.items()
                         if k.endswith('}embed') or (e.tag.endswith('}imagedata') and k.endswith('}id'))}
            has_special = any(e.tag.endswith(('}object', '}altChunk')) for e in body.iter())
        with pymupdf.open(pdf_path) as pdf:
            if pdf.needs_pass or not len(pdf):
                return {'status': 'failed', 'warnings': ['empty_or_locked_pdf']}
            texts = []
            images = set()
            drawings = 0
            for page in pdf:
                texts.append(page.get_text())
                images.update(i[0] for i in page.get_images())
                drawings += len(page.get_drawings())
            output_text = _normal(''.join(texts))
            if not output_text and not images and not drawings:
                return {'status': 'failed', 'warnings': ['empty_pdf']}
            if source_text:
                counts = Counter(source_text)
                coverage = sum((counts & Counter(output_text)).values()) / len(source_text)
                # Do not concatenate separate paragraphs: generated page numbers
                # and headers can occur between them in the PDF text stream.
                chunks = [p[i:i+20] for p in paragraphs for i in range(0, len(p), 20)]
                hits = sum(len(c) for c in chunks if c in output_text) / max(1, sum(map(len, chunks)))
                if coverage < .97 or hits < .90:
                    warnings.append('text_coverage')
            if image_ids and (not images or len(images) < len(image_ids)):
                warnings.append('image_coverage')
            if has_special:
                warnings.append('embedded_objects')
            return {'status': 'partial' if warnings else 'ok', 'warnings': warnings,
                    'pages': len(pdf)}
    except Exception:
        return {'status': 'failed', 'warnings': ['invalid_document_or_pdf']}


_WORD_SCRIPT = r'''
param([string]$Source, [string]$Target, [string]$OwnerFile)
$ErrorActionPreference = 'Stop'
[Console]::OutputEncoding = New-Object System.Text.UTF8Encoding
$word = $null
$doc = $null
$probe = $null
$owned = $false
$existing = @(Get-Process WINWORD -ErrorAction SilentlyContinue | ForEach-Object { $_.Id })
Add-Type -TypeDefinition 'using System; using System.Runtime.InteropServices; public static class WordWindowOwner { [DllImport("user32.dll")] public static extern uint GetWindowThreadProcessId(IntPtr hWnd, out uint processId); }'
try {
    $word = New-Object -ComObject Word.Application
    # A blank document supplies a real window handle even when Word is hidden.
    # Bind ownership to this COM object, never to a concurrent process guess.
    $probe = $word.Documents.Add()
    [uint32]$wordPid = 0
    [void][WordWindowOwner]::GetWindowThreadProcessId([IntPtr]$word.ActiveWindow.Hwnd, [ref]$wordPid)
    if ($wordPid -eq 0 -or $existing -contains $wordPid) { throw 'Word instance is not isolated' }
    $proc = Get-Process -Id $wordPid
    if ($proc.ProcessName -ne 'WINWORD') { throw 'Word process identity unavailable' }
    @{pid=$wordPid; ticks=$proc.StartTime.ToUniversalTime().Ticks.ToString()} | ConvertTo-Json | Set-Content -LiteralPath $OwnerFile -Encoding UTF8
    $owned = $true
    $word.Visible = $false
    $word.DisplayAlerts = 0
    $word.AutomationSecurity = 3
    $word.Options.UpdateLinksAtOpen = $false
    $word.Options.SaveNormalPrompt = $false
    $doc = $word.Documents.Open($Source, $false, $true, $false, '', '', $false, '', '', 0, 0, $false, $true, 0, $true)
    $doc.ExportAsFixedFormat($Target, 17)
} finally {
    if ($null -ne $doc) {
        try { $doc.Close(0) } catch {}
        [void][Runtime.InteropServices.Marshal]::FinalReleaseComObject($doc)
    }
    if ($null -ne $probe) {
        try { $probe.Close(0) } catch {}
        [void][Runtime.InteropServices.Marshal]::FinalReleaseComObject($probe)
    }
    if ($null -ne $word) {
        if ($owned) { try { $word.Quit(0) } catch {} }
        [void][Runtime.InteropServices.Marshal]::FinalReleaseComObject($word)
    }
}
'''


def _quiet_run(args, timeout=10):
    return subprocess.run(args, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                          timeout=timeout, creationflags=getattr(subprocess, 'CREATE_NO_WINDOW', 0))


def _cleanup_word(owner):
    # PID reuse is guarded by start time and process name; never terminate existing user Word.
    try:
        record = json.loads(owner.read_text(encoding='utf-8-sig'))
        pid, ticks = int(record['pid']), int(record['ticks'])
        script = ("$p=Get-Process -Id %d -ErrorAction SilentlyContinue; "
                  "if ($p -and $p.ProcessName -eq 'WINWORD' -and "
                  "$p.StartTime.ToUniversalTime().Ticks -eq %d) { Stop-Process -Id $p.Id -Force }" % (pid, ticks))
        _quiet_run(['powershell.exe', '-NoProfile', '-NonInteractive', '-Command', script])
    except (OSError, ValueError, KeyError, subprocess.SubprocessError):
        # No proven owner: leave concurrent automation/user processes untouched.
        pass


def _render(engine, source, destination, workdir, timeout):
    name, executable = engine
    workdir = Path(workdir)
    # Temp input prevents repair prompts or office bookkeeping from touching the submission.
    local = workdir / 'input.docx'
    shutil.copyfile(source, local)
    owner = workdir / 'word-owner.json'
    if name == 'word':
        script = workdir / 'export.ps1'
        script.write_text(_WORD_SCRIPT, encoding='utf-8-sig')
        args = ['powershell.exe', '-NoProfile', '-NonInteractive', '-ExecutionPolicy', 'Bypass',
                '-File', str(script), '-Source', str(local), '-Target', str(destination), '-OwnerFile', str(owner)]
    else:
        profile = (workdir / 'profile').resolve().as_uri()
        args = [executable, '-env:UserInstallation=' + profile, '--headless', '--nologo',
                '--nodefault', '--nofirststartwizard', '--convert-to', 'pdf:writer_pdf_Export',
                '--outdir', str(workdir), str(local)]
    log = (workdir / 'export.log').open('wb')
    process = subprocess.Popen(args, stdout=log, stderr=subprocess.STDOUT,
                               creationflags=getattr(subprocess, 'CREATE_NO_WINDOW', 0))
    try:
        if process.wait(timeout=timeout) != 0:
            log.flush()
            detail = (workdir / 'export.log').read_bytes().decode('utf-8', errors='replace')[-1800:]
            raise RuntimeError('native_export_failed: ' + detail)
        if name != 'word':
            shutil.move(str(workdir / 'input.pdf'), str(destination))
        if not Path(destination).is_file():
            raise RuntimeError('native_export_missing')
    finally:
        if process.poll() is None:
            if os.name == 'nt':
                try:
                    _quiet_run(['taskkill', '/PID', str(process.pid), '/T', '/F'])
                except (OSError, subprocess.SubprocessError):
                    process.kill()
            else:
                process.kill()
            process.wait(timeout=10)
        if name == 'word':
            _cleanup_word(owner)
        log.close()


def export(source, cache_dir):
    source, cache_dir = Path(source), Path(cache_dir)
    engines = _engines()
    if not engines:
        return {'status': 'unavailable', 'warnings': ['no_native_engine']}
    cache_dir.mkdir(parents=True, exist_ok=True)
    key = hashlib.sha256(cache_version().encode('utf-8') + source.read_bytes()).hexdigest()
    target, marker = cache_dir / (key + '.pdf'), cache_dir / (key + '.json')
    with _LOCK:
        if target.is_file() and marker.is_file():
            try:
                saved = json.loads(marker.read_text(encoding='utf-8'))
                checked = validate(source, target)
                if saved['status'] == checked['status'] == 'ok':
                    return dict(saved, path=str(target), original_path=str(source))
            except (ValueError, KeyError, OSError):
                pass
        best = None
        errors = []
        diagnostics = []
        for engine in engines:
            for attempt in range(2):
                with tempfile.TemporaryDirectory(prefix='docx-export-') as td:
                    output = Path(td) / 'export.pdf'
                    try:
                        _render(engine, source, output, Path(td), TIMEOUT)
                        checked = validate(source, output)
                        if checked['status'] in ('ok', 'partial'):
                            result = dict(checked, path=str(target), original_path=str(source), engine=engine[0])
                            if best is None or len(result['warnings']) < len(best['warnings']):
                                shutil.copyfile(output, target)
                                best = result
                            if result['status'] == 'ok':
                                marker.write_text(json.dumps(result), encoding='utf-8')
                                return result
                            break  # Same engine won't repair a verified loss on retry.
                        errors.extend(checked['warnings'])
                    except (OSError, RuntimeError, TimeoutError, subprocess.SubprocessError) as exc:
                        errors.append(type(exc).__name__)
                        diagnostics.append(str(exc)[-2000:])
        # Partial/failed conversions are deliberately not marked reusable successes.
        return best or {'status': 'failed', 'warnings': errors, 'diagnostics': diagnostics}
