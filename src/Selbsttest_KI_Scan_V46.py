"""Synthetic tests only. --windows exercises real local QR decoder and publication.
--portable simulates those Windows-specific operations in a disposable directory.
No Ollama requests; no access to real documents.
"""
import argparse, copy, io, json, os, shutil, sys, tempfile, types
from pathlib import Path
from unittest.mock import patch


def main():
    p=argparse.ArgumentParser(description=__doc__)
    mode=p.add_mutually_exclusive_group(required=True); mode.add_argument('--windows',action='store_true'); mode.add_argument('--portable',action='store_true')
    p.add_argument('config',type=Path); args=p.parse_args()
    if args.windows and os.name!='nt': raise RuntimeError('Windows required')
    if args.portable:
        # The container has no zxingcpp. Never do this in production or Windows test.
        try: import zxingcpp
        except ImportError: sys.modules['zxingcpp']=types.ModuleType('zxingcpp')
    import pymupdf, qrcode
    import archive_v4 as archive
    import ki_scan_v46 as scan
    import ki_scan_final_v46 as quality
    import ki_scan_review_v46 as review
    import ki_scan_identity_v46_r26 as base
    import ki_scan_text_v46, ki_scan_date_v46, ki_scan_ocr_v46, ki_scan_ocr_repair_v46
    cfg=archive.load(args.config)
    for module in (ki_scan_text_v46,ki_scan_date_v46,ki_scan_ocr_v46,ki_scan_ocr_repair_v46,base): module.selftest()
    assert 'bank' in cfg['routes']
    pages=['Musterbank AG\nKontoauszug Dezember 2026\nWil, 3. Dezember 2026','Allgemeine Informationen zum Kontoauszug']
    def fake(model,prompt,payload,schema):
        data=json.loads(payload)
        fields=schema.get('properties',{})
        if 'Phase ERKENNUNG' in prompt:
            ref=next(k for k,v in data.items() if 'Musterbank AG' in v)
            return dict(absender='Musterbank AG',sender_ref=ref,dokumentart='Kontoauszug',betreff='Kontoauszug Dezember 2026',subject_ref=ref)
        if 'Phase GEGENPRUEFUNG' in prompt:
            return dict(issuer='uncertain' if model==quality.SMALL else 'confirmed',subject='confirmed')
        if 'selection' in fields:
            chosen=next((x for x in data['options'] if x['value']=='2026-12-03'),None)
            return dict(selection=chosen['id'] if chosen else '',role='issue' if chosen else 'uncertain')
        if 'route' in fields: return dict(route='bank',entity=None)
        if 'verdict' in fields: return dict(verdict='confirmed')
        raise AssertionError('Unexpected prompt')
    class FakeLocal:
        def __call__(self,*a): return fake(*a)
        def close(self): pass
    def recover(_): return pages,[dict(page=i+1,status='UNCHANGED') for i in range(len(pages))]
    def make_pdf(path,strings):
        with pymupdf.open() as doc:
            for text in strings:
                page=doc.new_page(); page.insert_text((40,50),text)
            doc.save(path)
    def no_date(model,prompt,payload,schema):
        if 'Phase DATUM' in prompt: raise quality.Review('Date unresolved')
        return fake(model,prompt,payload,schema)
    class FakeNoDate(FakeLocal):
        def __call__(self,*a): return no_date(*a)
    class BadCategory(FakeLocal):
        def __call__(self,model,prompt,payload,schema):
            if 'route' in schema.get('properties',{}): return dict(route=None,entity=None)
            return fake(model,prompt,payload,schema)
    with tempfile.TemporaryDirectory(prefix='KI-Scan-V46-selftest-') as tmp:
        work=Path(tmp); sample=work/'sample.pdf'; make_pdf(sample,pages); h=scan.digest(sample)
        row=quality.inspect(sample,cfg,model_factory=FakeLocal,recover=recover,internal=True)
        assert row['status']=='IDENTITY_VALID',row
        assert row['model']==quality.LARGE and row['index']['datum']=='2026-12-03'
        assert row['index']['date_quote']=='3. Dezember 2026',row['index']
        assert row['classified']['route']=='bank' and row['proposed_path'].startswith('Finanzen/Bank/')
        assert scan.digest(sample)==h
        pending=quality.inspect(sample,cfg,model_factory=FakeNoDate,recover=recover,internal=True)
        assert pending['status']=='IDENTITY_VALID_DATE_PENDING' and pending['index']['datum']=='0000-00-00'
        assert pending['classified']['route']=='bank'
        bad=quality.inspect(sample,cfg,model_factory=BadCategory,recover=recover,internal=True)
        assert bad['status']=='IDENTITY_VALID' and bad['category_status']=='PENDING' and 'classified' not in bad
        class Focused(FakeLocal):
            def __call__(self,model,prompt,payload,schema):
                if 'Phase GEGENPRUEFUNG' in prompt:
                    return dict(issuer='confirmed',subject='confirmed') if 'Pruefe aktiv' in prompt else dict(issuer='neutral',subject='neutral')
                return fake(model,prompt,payload,schema)
        focused=quality.inspect(sample,cfg,model_factory=Focused,recover=recover,internal=True)
        assert focused['status']=='IDENTITY_VALID' and focused['model']==quality.LARGE
        class Suspect(FakeLocal):
            def __call__(self,model,prompt,payload,schema):
                if 'Phase ERKENNUNG' in prompt:
                    data=json.loads(payload); ref=next(iter(data)); name='5V Musterbank AG' if '5V Musterbank AG' in data[ref] else 'SV Musterbank AG'
                    return dict(absender=name,sender_ref=ref,dokumentart='Kontoauszug',betreff='Kontoauszug Dezember 2026',subject_ref=ref)
                if 'Phase GEGENPRUEFUNG' in prompt: return dict(issuer='confirmed',subject='confirmed')
                return fake(model,prompt,payload,schema)
        suspect_pages=[pages[0].replace('Musterbank AG','5V Musterbank AG'),pages[1]]
        alternative=[pages[0].replace('Musterbank AG','SV Musterbank AG'),pages[1]]
        with patch.object(quality,'recognise',lambda p:alternative[p.number]):
            visual=quality.inspect(sample,cfg,model_factory=Suspect,recover=lambda p:(suspect_pages,[dict(page=i+1,status='UNCHANGED') for i in range(2)]),internal=True)
        assert visual['status']=='REVIEW_VISUAL_OCR' and visual['index']['absender']=='SV Musterbank AG' and visual['status'] not in quality.VALID,visual
        many=pages+['Referenz '+str(i)+': 01.01.'+str(1900+i) for i in range(45)]
        date=quality.date_search(many,row['index'],quality.LARGE,FakeLocal(),quality.quiet)
        assert date['datum']=='2026-12-03',date
        assert scan.date_value(dict(datum='2026-12-00',precision='month'))=='2026-12'
        assert scan.date_value(dict(datum='2026-00-00',precision='year'))=='2026'
        assert scan.date_value(dict(datum='0000-00-00',precision='unknown'))==''
        for value in ('2026-13-00','2026-02-31','0000-00-01'):
            try: scan.date_value(dict(datum=value,precision='month' if value.endswith('-00') else 'day'))
            except ValueError: pass
            else: raise AssertionError('Invalid calendar prefix accepted')
        # PDF metadata write/readback and pixel-identical page rendering.
        out=work/'indexed.pdf'; scan.embed(sample,out,pending['index'],scan.pending_fields(),'test',h,h,pending,False)
        fields=review.xmp_fields(out)
        assert fields['documentdate']=='' and fields['documentDateStatus']=='DATE_PENDING' and fields['provider']=='Musterbank AG'
        with pymupdf.open(sample) as a,pymupdf.open(out) as b:
            assert len(a)==len(b)==2
            for i in range(len(a)): assert a[i].get_pixmap().samples==b[i].get_pixmap().samples
        assert scan.digest(sample)==h
        # Simulate all pipeline decisions with a three-page scan and actual QR on Windows.
        root=work/'root'
        for name in ('00_Eingang','01_Fertig','02_Pruefen','03_Originale','04_Protokolle','05_Temp','Programm'): (root/name).mkdir(parents=True)
        shutil.copyfile(args.config,root/'Programm'/'kategorien.json')
        src=root/'00_Eingang'/'batch.pdf'
        qr=qrcode.make(scan.legacy.MARK); stream=io.BytesIO(); qr.save(stream,format='PNG')
        with pymupdf.open() as doc:
            doc.new_page().insert_text((40,50),pages[0])
            doc.new_page().insert_image(pymupdf.Rect(100,100,400,400),stream=stream.getvalue())
            doc.new_page().insert_text((40,50),'Unklare Unterlagen mit genuegend Text fuer Testzwecke.')
            doc.save(src)
        source_hash=scan.digest(src)
        def portable_publish(src,folder,stem):
            for i in range(1,100):
                d=folder/(stem+('' if i==1 else f'_{i:03d}')+'.pdf')
                try:
                    with d.open('xb') as f: f.write(src.read_bytes())
                except FileExistsError: continue
                assert scan.digest(src)==scan.digest(d); return d
            raise RuntimeError('No free name')
        def portable_split(src,work,token):
            paths=[]
            with pymupdf.open(src) as doc:
                for i in (0,2):
                    path=work/f'part-{len(paths)+1}.pdf'
                    with pymupdf.open() as part: part.insert_pdf(doc,from_page=i,to_page=i); part.save(path)
                    paths.append(path)
            return paths
        def portable_json(path,value):
            with path.open('x',encoding='utf-8') as f: json.dump(value,f)
        def inspect_part(path,work,cfg,progress):
            if path.name=='part-2.pdf': return path,dict(status='REVIEW',reason='Simulated unresolved identity'),False
            return path,copy.deepcopy(pending),False
        from contextlib import ExitStack
        with ExitStack() as stack:
            if args.portable:
                stack.enter_context(patch.object(scan,'publish',portable_publish)); stack.enter_context(patch.object(scan.legacy,'split',portable_split)); stack.enter_context(patch.object(scan,'atomic_json',portable_json))
            stack.enter_context(patch.object(scan,'inspect_part',inspect_part))
            assert scan.process(src,root)
            assert not src.exists()
            originals=list((root/'03_Originale').glob('*.pdf')); assert len(originals)==1 and scan.digest(originals[0])==source_hash
            archived=list((root/'01_Fertig').rglob('*.pdf')); rejected=list((root/'02_Pruefen').glob('*.pdf'))
            assert len(archived)==len(rejected)==1
            assert review.xmp_fields(archived[0])['originalSHA256']==source_hash
            assert archived[0].name.startswith('0000-00-00_Musterbank-AG_Kontoauszug')
            assert rejected[0].with_suffix('.v46.json').exists()
            with pymupdf.open(archived[0]) as a,pymupdf.open(rejected[0]) as b: assert len(a)==len(b)==1
            # New approved retry: identical result, safe move, receipt and duplicate prevention.
            item=review.display_row(rejected[0],pending,root,cfg)
            manifest=root/'04_Protokolle'/'test-plan.json'
            scan.atomic_json(manifest,dict(format='ki-scan-v46-plan-1',mode='review',config_sha256=scan.digest(root/'Programm'/'kategorien.json'),complete=True,documents=[item]))
            saved_bytes=rejected[0].read_bytes(); sha=scan.digest(rejected[0]); marker=root/'Programm'/'processing.pending.json'; stop=root/'Programm'/'stop.request'
            review.apply(root,manifest,[rejected[0].name],stop,marker)
            assert not rejected[0].exists() and not marker.exists() and review.duplicate(root,sha)
            backups=list((root/'03_Originale'/'V46-Wiederverarbeitung').glob('*.pdf')); assert len(backups)==1 and backups[0].read_bytes()==saved_bytes
            assert len(list((root/'01_Fertig').rglob('*.pdf')))==2
            rejected[0].write_bytes(saved_bytes); review.apply(root,manifest,[rejected[0].name],stop,marker)
            assert rejected[0].exists() and len(list((root/'01_Fertig').rglob('*.pdf')))==2
    print('V4.6 technische Selbsttests OK ('+('Windows QR/Publikation' if args.windows else 'portable Simulation; kein Windows-QR/Dateisperrentest')+').')

if __name__=='__main__': main()
