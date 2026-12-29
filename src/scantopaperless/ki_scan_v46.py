"""KI-Scan V4.6: production pipeline using tested V4.5 transport and R2.6 identity.
Windows only for real publication. The installer does not replace V4.5.
"""
import datetime as dt
import json, os, re, tempfile, time, uuid
import xml.etree.ElementTree as ET
from pathlib import Path
import pymupdf
import archive_v4 as archive
import ki_scan_v45 as legacy
import ki_scan_final_v46 as quality

ROOT=legacy.ROOT
LOG=legacy.LOG
NS=legacy.NS
setup_logging=legacy.setup_logging
event=legacy.event
error_reason=legacy.error_reason
digest=legacy.digest
publish=legacy.publish


def safe_index(row):
    """No raw excerpts, recipient addresses or model reasoning in review sidecars."""
    a=row.get('index') or {}
    return {k:a[k] for k in ('absender','dokumentart','betreff','datum','precision','date_role','date_status','date_page','date_quote') if k in a}


def atomic_json(path,value):
    temp=path.with_name('.v46-'+uuid.uuid4().hex+'.tmp')
    try:
        with temp.open('x',encoding='utf-8') as f:
            json.dump(value,f,ensure_ascii=False,indent=2); f.flush(); os.fsync(f.fileno())
        # Windows: no overwrite, same directory.
        if os.name!='nt': raise RuntimeError('Windows required for publication')
        os.rename(temp,path)
    finally: temp.unlink(missing_ok=True)


def date_value(a):
    d=a.get('datum','0000-00-00'); precision=a.get('precision','unknown')
    if not re.fullmatch(r'[0-9]{4}-[0-9]{2}-[0-9]{2}',d): raise ValueError('Invalid date prefix')
    y,m,day=map(int,d.split('-'))
    if precision=='unknown' and d=='0000-00-00': return ''
    if precision=='year' and y and m==day==0: return d[:4]
    if precision=='month' and y and 1<=m<=12 and day==0: return d[:7]
    if precision=='day': return dt.date(y,m,day).isoformat()
    raise ValueError('Date precision mismatch')


def title(a):
    kind=a['dokumentart'].strip(); subject=a['betreff'].strip()
    if not kind or not subject: raise ValueError('Missing identity')
    # The document type is never lost to truncation. Avoid repeating it.
    return subject if quality.base.norm(kind) in quality.base.norm(subject) else kind+' - '+subject


def stem_for(a,folder):
    date_value(a)
    prefix=a['datum']+'_'+legacy.clean(a['absender'],65)+'_'
    budget=min(90,240-len(str(folder))-1-len(prefix)-9)
    if budget<15: raise ValueError('Path budget exceeded')
    # Explicit document type first, even if the expanded subject begins differently.
    value=title(a)
    if not quality.base.norm(value).startswith(quality.base.norm(a['dokumentart'])):
        value=a['dokumentart']+' - '+a['betreff']
    return prefix+legacy.clean(value,budget)


def embed(src,dest,a,fields,token,original_hash,part_hash,row,ocr,scope='batch',review_hash=''):
    value=date_value(a)
    record={'documentdate':value,'documentDatePrecision':a['precision'],
            'documentDateRole':a.get('date_role','uncertain'),'documentDateStatus':a.get('date_status','DATE_PENDING'),
            'documentDatePage':str(a.get('date_page','')),'documentDateOriginal':a.get('date_quote',''),'provider':a['absender'],
            'typeOfDocument':title(a),'documentType':a['dokumentart'],'subject':a['betreff'],
            'processingDate':dt.datetime.now().astimezone().isoformat(timespec='seconds'),
            'aiModel':row.get('model',''),'initialModel':quality.SMALL,'categoryModel':row.get('category_model',''),
            'analysisStrategy':'identity-first-quality','ocrPerformed':str(bool(ocr)).lower(),
            'analysisOcrSelected':str(row.get('ocr',{}).get('OCR_TEXT_SELECTED',0)),
            'originalSHA256':original_hash,'originalHashScope':scope,'sourcePartSHA256':part_hash,
            'reviewSourceSHA256':review_hash,'processingId':token,**fields}
    # Only a mapped source date expression is retained, never raw surrounding context.
    x='adobe:ns:meta/'; rdf='http://www.w3.org/1999/02/22-rdf-syntax-ns#'
    for p,u in [('x',x),('rdf',rdf),('ks',NS)]: ET.register_namespace(p,u)
    tree=ET.Element(f'{{{x}}}xmpmeta')
    desc=ET.SubElement(ET.SubElement(tree,f'{{{rdf}}}RDF'),f'{{{rdf}}}Description',{f'{{{rdf}}}about':''})
    for k,v in record.items(): ET.SubElement(desc,f'{{{NS}}}{k}').text=str(v)
    with pymupdf.open(src) as doc:
        count=len(doc); meta={k:v for k,v in (doc.metadata or {}).items() if k in {'title','author','subject','keywords','creator','producer','creationDate','modDate','trapped'} and v is not None}
        meta.update(title=title(a),author=a['absender'],subject=a['betreff'],keywords=', '.join([value,a['absender'],a['dokumentart']]),creator='KI-Scan V4.6')
        doc.set_metadata(meta); doc.set_xml_metadata(ET.tostring(tree,encoding='unicode')); doc.save(dest,garbage=3,deflate=True)
    with pymupdf.open(dest) as doc:
        xml=ET.fromstring(doc.get_xml_metadata())
        if len(doc)!=count or any(xml.findtext(f'.//{{{NS}}}{k}')!=str(v) for k,v in record.items()) or any(doc.metadata[k]!=meta[k] for k in ('title','author','subject','keywords','creator')):
            raise ValueError('Metadata or page count readback mismatch')


def pending_fields():
    return {**{k:'' for k in ('category','subcategory','entity','archivePath','archiveRoute')},'archiveStatus':'pending'}


def proposed_destination(root,row,config):
    """Read-only equivalent of the V4.4 archive folder selection."""
    if row.get('status') not in quality.VALID or 'classified' not in row or '_source' not in row:
        raise ValueError('Identity or category not approved')
    route,entity=archive.selection(row['classified'],row['_source'],config)
    current=root/'01_Fertig'; archive.plain_dir(current); anchor=current.resolve(strict=True)
    exists=True
    for segment in route['path']:
        part=entity if segment=='{entity}' else segment
        if not exists:
            current=current/part; continue
        matches=[p for p in current.iterdir() if p.name.casefold()==part.casefold()]
        if len(matches)>1: raise archive.ArchiveError('Ambiguous existing archive folder')
        if not matches and segment=='{entity}':
            candidates=[p for p in current.iterdir() if archive.SEG.fullmatch(p.name)]
            if route['entity']=='provider': matches=archive.provider_match(part,candidates)
            if not matches and any(archive.similar_entity(part,p.name) for p in candidates):
                raise archive.ArchiveError('Similar archive entity; verify and configure alias')
        child=matches[0] if matches else current/part
        if matches:
            archive.plain_dir(child)
            if not child.resolve(strict=True).is_relative_to(anchor): raise archive.ArchiveError('Archive path outside root')
        else: exists=False
        current=child
    stem_for(row['index'],current)
    return current


def destination(root,row,config):
    if row.get('status') not in quality.VALID: raise ValueError('Identity not approved')
    a=row['index']; folder=root/'02_Pruefen'; fields=pending_fields()
    if 'classified' in row and '_source' in row:
        try:
            expected=proposed_destination(root,row,config)
            folder,fields=archive.destination(root/'01_Fertig',row['classified'],row['_source'],config)
            if folder!=expected: raise archive.ArchiveError('Archive changed since plan')
            fields['archiveStatus']='assigned'
            return folder,stem_for(a,folder),fields
        except (ValueError,OSError): folder=root/'02_Pruefen'; fields=pending_fields()
    archive.plain_dir(folder)
    return folder,stem_for(a,folder),fields

def persist_review(dest,row,token):
    info={'file':dest.name,'sha256':digest(dest),'processingId':token,'status':row.get('status','REVIEW'),'index':safe_index(row),'model':row.get('model',''),'category_status':row.get('category_status','PENDING'),'reason':row.get('reason','')}
    atomic_json(dest.with_suffix('.v46.json'),info)


def ensure_dirs(root):
    for name in ('00_Eingang','01_Fertig','02_Pruefen','03_Originale','04_Protokolle','05_Temp'):
        archive.plain_dir(root/name)


def inspect_part(p,work,config,progress):
    # Preserve V4.5 searchable-PDF OCR for textless pages. If it fails, keep the
    # source and use targeted text-only OCR, but do not auto-archive that result.
    best=p; persistent=False; failed=False
    try:
        best,_,persistent=legacy.ocr_if_needed(p,work)
        with pymupdf.open(p) as a,pymupdf.open(best) as b:
            if len(a)!=len(b): raise ValueError('OCR page count changed')
    except Exception:
        best=p; persistent=False; failed=True
    row=quality.inspect(best,config,progress,internal=True)
    if failed and row.get('status') in quality.VALID:
        row.update(status='REVIEW_OCR',reason='Persistent OCR failed; source retained')
    return best,row,persistent


def process(src,root):
    ensure_dirs(root)
    config=archive.load(root/'Programm'/'kategorien.json')
    token=dt.datetime.now().strftime('%Y%m%d-%H%M%S')+'-'+uuid.uuid4().hex[:10]
    started=time.monotonic(); before=digest(src)
    original=publish(src,root/'03_Originale',token+'_Original')
    if digest(original)!=before or digest(src)!=before: raise RuntimeError('Original verification failed; input retained')
    event(token,'Original secured',path=original,sha256=before)
    with tempfile.TemporaryDirectory(prefix=token+'-',dir=root/'05_Temp') as tmp:
        work=Path(tmp)
        try: parts=legacy.split(original,work,token)
        except Exception as exc:
            event(token,'Split failed',reason=error_reason(exc)); return False
        if not parts: return False
        for n,part in enumerate(parts,1):
            part_hash=digest(part); best=part; row={}; ocr=False
            def progress(**kw):
                # Only phases/counts/model/route; no text excerpts or model reasons.
                event(token,'Analysis',part=n,**{k:v for k,v in kw.items() if k in ('phase','model','window','total','pages','route','pages_checked','candidates')})
            try:
                best,row,ocr=inspect_part(part,work,config,progress)
                if row['status'] not in quality.VALID: raise quality.Review('Identity or OCR requires review')
                folder,stem,fields=destination(root,row,config)
                output=work/f'indexed-{n}.pdf'
                embed(best,output,row['index'],fields,token,before,part_hash,row,ocr)
            except Exception as exc:
                # Publication is outside metadata/AI handling; I/O error retains batch marker.
                dest=publish(best,root/'02_Pruefen',f'{token}_Dokument-{n:03d}')
                if row.get('status') in quality.VALID: row['status']='REVIEW_TECHNICAL'
                row.setdefault('status','REVIEW'); row.setdefault('reason',error_reason(exc))
                persist_review(dest,row,token)
                event(token,'Part review',part=n,path=dest,status=row['status'])
                continue
            dest=publish(output,folder,stem)
            if fields['archiveStatus']=='pending': persist_review(dest,row,token)
            event(token,'Part finished' if fields['archiveStatus']=='assigned' else 'Part indexed review',part=n,path=dest,metadata_verified=True,date_status=row['index']['date_status'],model=row['model'])
    if digest(src)!=before or digest(original)!=before: raise RuntimeError('Input or original changed; retained')
    src.unlink(); event(token,'Complete',seconds=round(time.monotonic()-started,2)); return True

if __name__=='__main__':
    raise SystemExit('Use KI-Scan-V46-starten.cmd after local acceptance test.')
