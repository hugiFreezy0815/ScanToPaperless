"""Install V4.6 beside V4.5; never overwrite previous versions or data."""
import os, sys, tempfile, hashlib, subprocess
from pathlib import Path
ROOT=Path(r'H:\KI-Scan\Programm')
HERE=Path(__file__).resolve().parent
NEW=('ki_scan_final_v46.py','ki_scan_v46.py','ki_scan_review_v46.py','ki_scan_control_v46.py','Selbsttest_KI_Scan_V46.py')
DEPS=('ki_scan_identity_v46_r26.py','ki_scan_quality_v46_r24.py','ki_scan_text_v46.py','ki_scan_date_v46.py','ki_scan_ocr_repair_v46.py','ki_scan_ocr_v46.py')
REQUIRED=('ki_scan_v45.py','ki_scan_control_v45.py','ki_scan_watch_v3.py','ki_scan_v3.py','archive_v4.py','kategorien.json')
def cmd(args):
    return ('@echo off\ncd /d H:\\KI-Scan\\Programm\n"H:\\KI-Scan\\Programm\\.venv\\Scripts\\python.exe" -B "H:\\KI-Scan\\Programm\\ki_scan_control_v46.py" '+args+'\npause\n').encode('ascii')
def main():
    if os.name!='nt': raise RuntimeError('Windows required')
    import msvcrt
    if Path(sys.executable).resolve()!=(ROOT/'.venv'/'Scripts'/'python.exe').resolve(): raise RuntimeError('Use existing KI-Scan venv')
    for name in REQUIRED:
        if not (ROOT/name).is_file(): raise RuntimeError('Missing local dependency: '+name)
    with (ROOT/'watcher.lock').open('a+b') as lock:
        lock.seek(0,2)
        if not lock.tell(): lock.write(b'0'); lock.flush()
        lock.seek(0); msvcrt.locking(lock.fileno(),msvcrt.LK_NBLCK,1)
        try:
            if any((ROOT/n).exists() for n in ('processing.pending.json','stop.request')): raise RuntimeError('Pending batch or stop request; inspect before installation')
            outputs={n:(HERE/n).read_bytes() for n in NEW}
            for n in DEPS:
                data=(HERE/n).read_bytes(); dest=ROOT/n
                if dest.exists():
                    if dest.read_text(encoding='utf-8-sig')!=(HERE/n).read_text(encoding='utf-8-sig'): raise RuntimeError('Local dependency differs: '+n)
                else: outputs[n]=data
            outputs.update({'KI-Scan-V46-starten.cmd':cmd(''),'KI-Scan-V46-beenden.cmd':cmd('--stop'),'KI-Scan-V46-Pruefung.cmd':cmd('--preview-review'),'KI-Scan-V46-Archivtest.cmd':cmd('--preview-archive')})
            for name,data in outputs.items():
                if name.endswith('.py'): compile(data,name,'exec')
                p=ROOT/name
                if p.exists() and p.read_bytes()!=data: raise RuntimeError('Existing different V4.6 file: '+name)
            # Run local Windows selftest BEFORE writing program files.
            env=dict(os.environ,PYTHONPATH=str(ROOT),PYTHONDONTWRITEBYTECODE='1')
            subprocess.run([sys.executable,'-B',str(HERE/'Selbsttest_KI_Scan_V46.py'),'--windows',str(ROOT/'kategorien.json')],check=True,env=env,cwd=HERE)
            created=[]
            try:
                for name,data in outputs.items():
                    target=ROOT/name
                    if target.exists(): continue
                    with tempfile.NamedTemporaryFile(dir=ROOT,prefix='.v46-',delete=False) as f:
                        tmp=Path(f.name); f.write(data); f.flush(); os.fsync(f.fileno())
                    try: os.rename(tmp,target); created.append(target)
                    finally: tmp.unlink(missing_ok=True)
            except BaseException:
                for p in created: p.unlink(missing_ok=True)
                raise
            print('V4.6 installiert; lokaler technischer Selbsttest OK. V4.5 unveraendert. Erst Vorschau und Realabnahme ausfuehren.')
        finally:
            lock.seek(0); msvcrt.locking(lock.fileno(),msvcrt.LK_UNLCK,1)
if __name__=='__main__': main()
