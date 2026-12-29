"""Controlled review processing. Called only under the shared Windows controller lock."""
import datetime as dt
import json, os, re, stat, tempfile, uuid
from pathlib import Path
import xml.etree.ElementTree as ET
import pymupdf
import archive_v4 as archive
import ki_scan_v46 as scan
import ki_scan_final_v46 as quality


def plain_file(path):
    s=path.lstat()
    if not stat.S_ISREG(s.st_mode) or getattr(s,'st_file_attributes',0)&0x400:
        raise ValueError('Unsafe source file')


def display_row(path,row,root,config):
    result={'file':path.name,'sha256':scan.digest(path),'status':row.get('status','REVIEW'),
            'index':scan.safe_index(row),'model':row.get('model',''),'category_model':row.get('category_model',''),
            'route':row.get('classified',{}).get('route'),'entity':row.get('classified',{}).get('entity'),
            'proposed_path':row.get('proposed_path',''),'pages':row.get('pages'),
            'reason':row.get('reason',''),'category_status':row.get('category_status','')}
    result['eligible']=row.get('status') in quality.VALID and bool(result['route'])
    if result['eligible']:
        try:
            folder=scan.proposed_destination(root,row,config)
            result['proposed_path']=folder.relative_to(root/'01_Fertig').as_posix()
            result['proposed_filename']=scan.stem_for(row['index'],folder)+'.pdf'
        except (ValueError,OSError):
            result['eligible']=False; result['category_status']='FOLDER_REVIEW'
    return result


def preview(root,stop,archive_sample=False):
    scan.ensure_dirs(root); cfgpath=root/'Programm'/'kategorien.json'; config=archive.load(cfgpath)
    cfg_hash=scan.digest(cfgpath)
    base=root/('01_Fertig' if archive_sample else '02_Pruefen')
    paths=sorted(base.rglob('*.pdf') if archive_sample else base.glob('*.pdf'))
    if archive_sample: paths=paths[:4]
    rows=[]
    for i,path in enumerate(paths,1):
        if stop.exists(): break
        plain_file(path)
        print(json.dumps({'document':i,'total':len(paths),'file':path.name},ensure_ascii=True),flush=True)
        before=scan.digest(path)
        with tempfile.TemporaryDirectory(prefix='v46-preview-',dir=root/'05_Temp') as tmp:
            _,row,_=scan.inspect_part(path,Path(tmp),config,lambda **kw: print(json.dumps({k:v for k,v in kw.items() if k in ('phase','model','window','total','pages','route','pages_checked','candidates')},ensure_ascii=True),flush=True))
        if scan.digest(path)!=before: raise RuntimeError('Review source changed during preview')
        item=display_row(path,row,root,config); item['file']=str(path.relative_to(base)); rows.append(item)
        print(json.dumps(item,ensure_ascii=True),flush=True)
    if scan.digest(cfgpath)!=cfg_hash: raise RuntimeError('Configuration changed during preview')
    tag=dt.datetime.now().strftime('%Y%m%d-%H%M%S')+'-'+uuid.uuid4().hex[:8]
    manifest=root/'04_Protokolle'/f'V46-{"Archivtest" if archive_sample else "Vorschau"}-{tag}.json'
    scan.atomic_json(manifest,{'format':'ki-scan-v46-plan-1','mode':'archive' if archive_sample else 'review','config_sha256':cfg_hash,'complete':len(rows)==len(paths),'documents':rows})
    print(json.dumps({'manifest':str(manifest),'documents':len(rows),'eligible':sum(x['eligible'] for x in rows),'complete':len(rows)==len(paths)},ensure_ascii=True),flush=True)
    return manifest


def xmp_fields(path):
    with pymupdf.open(path) as doc:
        text=doc.get_xml_metadata()
        if not text: return {}
        try: tree=ET.fromstring(text)
        except ET.ParseError: return {}
        return {el.tag.split('}',1)[1]:el.text or '' for el in tree.iter() if el.tag.startswith('{'+scan.NS+'}')}


def original_info(root,src,sha):
    fields=xmp_fields(src)
    old=fields.get('originalSHA256','')
    if re.fullmatch('[0-9a-fA-F]{64}',old):
        return old.lower(),fields.get('originalHashScope','legacy-metadata')
    token=re.match(r'^(\d{8}-\d{6}-[0-9a-f]{10})_Dokument-\d{3}',src.name)
    if token:
        batch=root/'03_Originale'/(token[1]+'_Original.pdf')
        if batch.is_file():
            plain_file(batch); return scan.digest(batch),'batch-by-processing-id'
    return sha,'review-source'


def duplicate(root,sha):
    receipts=root/'04_Protokolle'/'V46-Wiederverarbeitung'
    if (receipts/(sha+'.json')).exists(): return True
    for p in (root/'01_Fertig').rglob('*.pdf'):
        plain_file(p)
        if scan.digest(p)==sha: return True
        fields=xmp_fields(p)
        if sha in (fields.get('reviewSourceSHA256'),fields.get('sourcePartSHA256')): return True
    return False


def same_plan(a,b):
    # Approval is for these exact visible index and classification values.
    return all(a.get(k)==b.get(k) for k in ('sha256','index','route','entity','proposed_path','eligible'))


def apply(root,manifest,names,stop,pending):
    scan.ensure_dirs(root); cfgpath=root/'Programm'/'kategorien.json'; config=archive.load(cfgpath)
    plain_file(manifest)
    plan=json.loads(manifest.read_text(encoding='utf-8-sig'))
    if plan.get('format')!='ki-scan-v46-plan-1' or plan.get('mode')!='review' or not plan.get('complete') or plan.get('config_sha256')!=scan.digest(cfgpath):
        raise ValueError('Invalid, incomplete or stale preview')
    approved=[r for r in plan['documents'] if r.get('eligible') and (names==['--all-valid'] or r['file'] in names)]
    if not approved or (names!=['--all-valid'] and set(names)!={r['file'] for r in approved}): raise ValueError('Explicit valid approval required')
    for approved_row in approved:
        if stop.exists(): return
        name=approved_row['file']
        if Path(name).name!=name or not name.lower().endswith('.pdf'): raise ValueError('Invalid review name')
        src=root/'02_Pruefen'/name
        if not src.exists(): print('SKIP missing:',name,flush=True); continue
        plain_file(src); sha=scan.digest(src)
        if sha!=approved_row['sha256'] or duplicate(root,sha): print('SKIP changed or already published:',name,flush=True); continue
        if scan.digest(cfgpath)!=plan['config_sha256']: raise ValueError('Configuration changed')
        token='V46-Retry-'+dt.datetime.now().strftime('%Y%m%d-%H%M%S')+'-'+uuid.uuid4().hex[:8]
        with tempfile.TemporaryDirectory(prefix='v46-retry-',dir=root/'05_Temp') as tmp:
            work=Path(tmp); best,row,ocr=scan.inspect_part(src,work,config,lambda **kw: print(json.dumps({k:v for k,v in kw.items() if k in ('phase','model','window','total','route')},ensure_ascii=True),flush=True))
            new=display_row(src,row,root,config)
            if not same_plan(approved_row,new): print('SKIP new analysis differs; new preview required:',name,flush=True); continue
            # From here, any interruption is deliberately blocked by the shared pending marker.
            scan.atomic_json(pending,{'source':str(src),'sha256':sha,'operation':'V46-approved-retry','token':token})
            folder,stem,fields=scan.destination(root,row,config)
            if fields['archiveStatus']!='assigned' or folder.relative_to(root/'01_Fertig').as_posix()!=approved_row['proposed_path']:
                pending.unlink(); print('SKIP ambiguous existing archive folder:',name,flush=True); continue
            original_hash,scope=original_info(root,src,sha)
            out=work/'indexed.pdf'; scan.embed(best,out,row['index'],fields,token,original_hash,sha,row,ocr,scope,sha)
            if scan.digest(src)!=sha: raise RuntimeError('Review source changed; pending retained')
            dest=scan.publish(out,folder,stem)
            if scan.digest(dest)!=scan.digest(out): raise RuntimeError('Published file verification failed')
            receipts=root/'04_Protokolle'/'V46-Wiederverarbeitung'; receipts.mkdir(exist_ok=True); archive.plain_dir(receipts)
            backup=root/'03_Originale'/'V46-Wiederverarbeitung'; backup.mkdir(exist_ok=True); archive.plain_dir(backup)
            saved=backup/(sha[:16]+'_'+name)
            if saved.exists(): raise RuntimeError('Review backup already exists; pending retained')
            scan.atomic_json(receipts/(sha+'.json'),{'source':name,'sourceSHA256':sha,'destination':str(dest),'destinationSHA256':scan.digest(dest),'backup':str(saved),'token':token})
            if scan.digest(src)!=sha: raise RuntimeError('Review source changed; pending retained')
            os.rename(src,saved)
            if scan.digest(saved)!=sha: raise RuntimeError('Review backup verification failed')
            side=src.with_suffix('.v46.json')
            if side.exists():
                plain_file(side); os.rename(side,saved.with_suffix('.v46.json'))
            pending.unlink()
            print('ARCHIVED:',str(dest),flush=True)
