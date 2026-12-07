"""No fitting/writes. python smoke_test.py [--database]"""
import argparse,json
from pathlib import Path
from datetime import datetime
from teduh_backend import create_app

def main():
    p=argparse.ArgumentParser(description=__doc__);p.add_argument('--database',action='store_true');args=p.parse_args()
    app=create_app();app.config['TEDUH_REFRESH_WEATHER']=False
    client=app.test_client();checks=[]
    def check(name,condition):
        if not condition:raise AssertionError(name)
        checks.append(name)
    check('Model health',client.get('/api/health').status_code==200)
    response=client.get('/api/ridership?date=2026-12-05');body=response.get_json()
    check('Four saved-model cards',response.status_code==200 and len(body['modes'])==4)
    check('Explicit reliability',all(x['estimate_status']=='experimental' for x in body['modes']))
    check('Invalid model date',client.get('/api/ridership?date=not-a-date').status_code==400)
    check('Unsupported horizon',client.get('/api/ridership?date=2099-01-01').get_json()['status']=='unavailable')
    check('Weather requires location',client.get('/api/weather').status_code==400)
    check('Routes require origin and destination',client.get('/api/routes').status_code==400)
    if args.database:
        check('Neon reachable',client.get('/api/ready').status_code==200)
        response=client.get('/api/locations?q=Melawai&limit=20');check('Nationwide location endpoint',response.status_code==200)
        locs=response.get_json()['locations'];check('Melawai resolved',any(x['adm4']=='31.74.07.1001' for x in locs))
        check('Invalid pagination',client.get('/api/locations?limit=101').status_code==400)
        check('Unknown location',client.get('/api/weather?adm4=00.00.00.0000&date=2026-12-05').status_code==404)
        response=client.get('/api/weather?adm4=31.74.07.1001&date=2026-12-05&from=09:00&until=18:00');body=response.get_json()
        check('Archived weather endpoint',response.status_code==200 and body['location']['adm4']=='31.74.07.1001')
        check('Archived forecasts labelled',body['data_kind']=='archived_forecast' and body['is_historical'])
        check('Available historical slots',len(body['forecasts'])>0)
        a=datetime.fromisoformat(body['period_start_utc']);b=datetime.fromisoformat(body['period_end_utc'])
        check('Exact time boundaries',all(a<=datetime.fromisoformat(x['valid_at_utc'])<b for x in body['forecasts']))
        check('No mixed issue grids',len({x['analysis_date_utc'] for x in body['forecasts']})==1)
        response=client.get('/api/routes?origin_adm4=31.74.07.1001&destination_adm4=31.73.03.1008')
        check('Static direct-district route',response.status_code==200 and any(x['route_short_name']=='1' for x in response.get_json()['routes']))
        response=client.get('/api/weather?adm4=31.74.07.1001&date=2099-01-01')
        check('Missing forecasts explicit',response.status_code==200 and response.get_json()['status']=='no_forecast' and not response.get_json()['forecasts'])
        response=client.get('/api/locations?q=Makassar&limit=2');check('Outside-Jakarta catalog',response.status_code==200 and response.get_json()['locations'])
        adm4=response.get_json()['locations'][0]['adm4']
        response=client.get('/api/weather',query_string={'adm4':adm4,'date':'2026-12-05'})
        check('Outside-region weather without transport',response.status_code==200 and response.get_json()['transport'] is None)
        response=client.get('/api/ridership',query_string={'adm4':adm4,'date':'2026-12-05'})
        check('Outside-region demand hidden',response.status_code==200 and not response.get_json()['modes'])
    print(json.dumps({'passed':checks,'check_count':len(checks),'database_checked':args.database,'live_refresh_tested':False,'database_writes':False},indent=2))
if __name__=='__main__':main()
