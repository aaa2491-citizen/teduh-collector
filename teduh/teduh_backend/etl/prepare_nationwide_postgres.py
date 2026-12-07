"""Normalize Keshia's unchanged 32-column cleaned export for lossless PostgreSQL storage.
No geography filter. Shared metadata and weather text are stored once, not discarded.
"""
from pathlib import Path
from collections import Counter
import csv,json,hashlib,argparse
ROOT=Path(__file__).resolve().parent.parent
LOC=['adm1','adm2','adm3','adm4','province','city','district','village','latitude','longitude','location_timezone']
ISSUE=['source_id','adm4','analysis_date_raw','analysis_date_utc','retrieved_at_utc','last_seen_at_utc','scope','source']
METRICS=['temperature_c','precipitation_raw','wind_speed_raw','visibility_raw','humidity_pct','cloud_cover_pct','wind_direction_deg']
JABO_CITIES={'32.01','32.16','32.71','32.75','32.76','36.03','36.71','36.74'}
def signature(values):return hashlib.sha256(json.dumps(values,ensure_ascii=False,separators=(',',':')).encode()).hexdigest()
def write(path,fields,rows):
 with path.open('w',newline='',encoding='utf-8') as f:
  w=csv.writer(f);w.writerow(fields);w.writerows(rows)
def main():
 p=argparse.ArgumentParser(description=__doc__)
 p.add_argument('--csv',type=Path,default=ROOT/'outputs/nationwide/nationwide_bmkg_forecast_clean.csv')
 p.add_argument('--output-dir',type=Path,default=ROOT/'outputs/nationwide/postgres_import')
 a=p.parse_args();a.output_dir.mkdir(parents=True,exist_ok=True)
 with a.csv.open('rb') as f:checksum=hashlib.file_digest(f,'sha256').hexdigest()
 cache=a.output_dir/'manifest.json'
 if cache.exists():
  d=json.loads(cache.read_text())
  if d['source_sha256']==checksum:print('Existing normalized import matches the cleaned source.');return
  raise ValueError('Different source export; use a separate output directory')
 locations={};versions={};issues={};conditions={};directions={};visibilities={};provinces={};cities={};districts={}
 slot_fields=['issue_id','valid_at_utc']+METRICS+['condition_id','wind_direction_id','wind_direction_to_id','visibility_text_id']
 counts=Counter()
 def lookup(mapping,key):
  if key not in mapping:mapping[key]=len(mapping)+1
  return mapping[key]
 with a.csv.open(newline='',encoding='utf-8') as f,(a.output_dir/'slots.csv').open('w',newline='',encoding='utf-8') as g:
  reader=csv.DictReader(f);writer=csv.writer(g);writer.writerow(slot_fields)
  for row in reader:
   loc=tuple(row[k] for k in LOC)
   version=lookup(versions,loc)
   issue_key=row['source_id']
   if issue_key not in issues:
    issues[issue_key]=(len(issues)+1,version,tuple(row[k] for k in ISSUE))
   issue_id,prior_version,issue=issues[issue_key]
   if prior_version!=version or issue!=tuple(row[k] for k in ISSUE):raise ValueError('Inconsistent metadata within source document')
   rank=(row['analysis_date_utc'],row['last_seen_at_utc'])
   if row['adm4'] not in locations or rank>locations[row['adm4']][0]:locations[row['adm4']]=(rank,loc)
   provinces[row['adm1']]=row['province'];cities[row['adm2']]=(row['adm1'],row['city'])
   districts[row['adm3']]=(row['adm2'],row['district'],row['city'])
   condition=lookup(conditions,(row['weather_code'],row['weather_description_id'],row['weather_description_en']))
   direction=lookup(directions,row['wind_direction']) if row['wind_direction'] else ''
   direction_to=lookup(directions,row['wind_direction_to']) if row['wind_direction_to'] else ''
   visibility=lookup(visibilities,row['visibility_text']) if row['visibility_text'] else ''
   values=[]
   for k in METRICS:
    v=row[k]
    if k in ('humidity_pct','cloud_cover_pct','wind_direction_deg') and v:
     n=float(v)
     if not n.is_integer():raise ValueError(f'Non-integral {k}: {v}')
     v=int(n)
    values.append(v)
   writer.writerow([issue_id,row['valid_at_utc'],*values,condition,direction,direction_to,visibility])
   counts['slots']+=1
   if counts['slots']%1_000_000==0:print(f"Prepared {counts['slots']:,} nationwide slots",flush=True)
 write(a.output_dir/'provinces.csv',['adm1','province'],sorted(provinces.items()))
 write(a.output_dir/'cities.csv',['adm2','adm1','city','is_jabodetabek'],
       [(k,*v,str(k.startswith('31.') or k in JABO_CITIES).lower()) for k,v in sorted(cities.items())])
 write(a.output_dir/'districts.csv',['adm3','adm2','kecamatan','city'],[(k,*v) for k,v in sorted(districts.items())])
 write(a.output_dir/'locations.csv',['adm4','adm3','village','latitude','longitude','location_timezone'],
       [(loc[3],loc[2],loc[7],loc[8],loc[9],loc[10]) for _,loc in locations.values()])
 write(a.output_dir/'location_versions.csv',['location_version_id','location_signature',*LOC],
       [(i,signature(loc),*loc) for loc,i in versions.items()])
 write(a.output_dir/'issues.csv',['issue_id','location_version_id',*ISSUE],
       [(i,v,*data) for i,v,data in issues.values()])
 write(a.output_dir/'conditions.csv',['condition_id','weather_code','weather_description_id','weather_description_en'],
       [(i,*key) for key,i in conditions.items()])
 write(a.output_dir/'directions.csv',['direction_id','direction_text'],[(i,key) for key,i in directions.items()])
 write(a.output_dir/'visibility_texts.csv',['visibility_text_id','visibility_text'],[(i,key) for key,i in visibilities.items()])
 counts.update(locations=len(locations),location_versions=len(versions),issues=len(issues),provinces=len(provinces),
               cities=len(cities),districts=len(districts),conditions=len(conditions),directions=len(directions),visibility_texts=len(visibilities))
 manifest={'source_csv':str(a.csv),'source_sha256':checksum,'source_csv_bytes':a.csv.stat().st_size,
           'counts':dict(counts),'all_32_source_fields_retained':True,'location_filter_applied':False,
           'jabodetabek_city_codes':sorted(k for k in cities if k.startswith('31.') or k in JABO_CITIES),
           'files':{f.name:f.stat().st_size for f in a.output_dir.glob('*.csv')}}
 cache.write_text(json.dumps(manifest,indent=2,ensure_ascii=False)+'\n')
 print(json.dumps(manifest,indent=2,ensure_ascii=False))
if __name__=='__main__':main()
