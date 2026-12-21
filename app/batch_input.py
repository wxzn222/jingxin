"""Resolve the current batch's readable Excel, including Excel inside ZIPs."""
import hashlib
import io
import zipfile
from pathlib import Path
from tempfile import TemporaryDirectory

MAX_TABLE = 64 * 1024 * 1024
MAX_NESTED = 256 * 1024 * 1024

def resolve_roster(inbox, cache):
    from roster import read_roster, read_rows, NAME_HEADERS
    inbox, cache = Path(inbox), Path(cache)
    errors=[]
    def inspect(path, label):
        try:
            rows = read_rows(path)
            if not any(str(cell).strip() in NAME_HEADERS for row in rows[:25] for cell in row):
                errors.append(label)
                return None
            count=len(read_roster(path)['companies'])
            if count:
                return {'ok':True,'path':str(path),'name':label,'companies':count}
        except Exception:
            pass
        errors.append(label)
    def archives(blob, label, depth=0):
        try:
            with zipfile.ZipFile(blob) as z:
                for item in z.infolist():
                    ext=Path(item.filename).suffix.lower()
                    if item.is_dir() or Path(item.filename).name.startswith('~$'): continue
                    if ext in ('.xls','.xlsx') and item.file_size <= MAX_TABLE:
                        data=z.read(item)
                        dest=cache/'rosters'/(hashlib.sha256(data).hexdigest()+ext)
                        dest.parent.mkdir(parents=True,exist_ok=True)
                        if not dest.exists(): dest.write_bytes(data)
                        result=inspect(dest,label+' / '+item.filename)
                        if result: return result
                    elif ext=='.zip' and depth<3 and item.file_size<=MAX_NESTED:
                        result=archives(io.BytesIO(z.read(item)),label+' / '+item.filename,depth+1)
                        if result: return result
        except (OSError,ValueError,zipfile.BadZipFile,RuntimeError):
            pass
    if inbox.is_dir():
        files=sorted(p for p in inbox.rglob('*') if p.is_file() and not p.name.startswith('~$'))
        tables=[p for p in files if p.suffix.lower() in ('.xls','.xlsx')]
        tables.sort(key=lambda p:(not any(k in p.name for k in ('名单','导出','创新型中小企业')),str(p)))
        for p in tables:
            result=inspect(p,str(p.relative_to(inbox)))
            if result: return result
        for p in files:
            if p.suffix.lower()=='.zip':
                result=archives(p,str(p.relative_to(inbox)))
                if result: return result
    return {'ok':False,'name':'','msg':('企业名单Excel无法读取或没有企业名称，请重新上传本批次“创新型中小企业导出Excel”。' if errors else '缺少必传的企业名单Excel，请上传本批次“创新型中小企业导出Excel”后再启动。')}
