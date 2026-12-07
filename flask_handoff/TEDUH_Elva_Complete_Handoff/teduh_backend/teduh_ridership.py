"""Load once at app startup. Prediction never fits a model or queries a database."""
import json, math, copy
from pathlib import Path
from datetime import date
from functools import lru_cache

class RidershipPredictor:
    def __init__(self, model_path):
        self.bundle=json.loads(Path(model_path).read_text())
        if self.bundle['format_version'] != 1:raise ValueError('Unsupported prediction artifact.')

    @lru_cache(maxsize=128)
    def _predict(self, date_text):
        day=date.fromisoformat(date_text)
        cutoff=date.fromisoformat(self.bundle['training_data_through'])
        horizon=(day-cutoff).days
        common={'date':day.isoformat(),'model_version':self.bundle['model_version'],
                'training_data_through':cutoff.isoformat(),'scope':'daily_network',
                'weather_used_in_ridership_model':False,'forecast_horizon_days':horizon}
        if not 1 <= horizon <= self.bundle['maximum_serving_horizon_days']:
            return {**common,'status':'unavailable','modes':[],
                    'message':'Date outside the supported post-training window; refresh the model or use an archived historical result.'}
        trend=(day-date(2024,1,1)).days
        phase=2*math.pi*(day.timetuple().tm_yday-1)/365.25
        features=[trend,math.sin(phase),math.cos(phase)]
        cards=[]
        for mode,item in self.bundle['modes'].items():
            prediction=max(0.,item['intercept']+sum(a*b for a,b in zip(item['numeric_coefficients'],features))+item['weekday_effects'][str(day.weekday())])
            usual=item['weekday_baseline'][str(day.weekday())]
            delta=prediction/usual-1;threshold=item['threshold_fraction']
            label='Busier' if delta>threshold+1e-12 else ('Quieter' if delta < -threshold-1e-12 else 'Usual')
            cards.append({'transport_mode':mode,'display_mode':item['display_mode'],
                          'predicted_daily_passengers':round(prediction),
                          'usual_weekday_passengers':usual,'expected_vs_usual_pct':round(delta*100,2),
                          'demand_label':label,'label_threshold_pct':round(threshold*100,2),
                          'estimate_status':item['estimate_status'],
                          'weather_effect_claim':False})
        return {**common,'status':'ok','modes':cards,
                'message':'Daily network estimates, not live occupancy or route-specific crowding. Demand labels use provisional empirical error bands.'}

    def predict(self,date_text):
        # Do not let callers mutate the cached payload.
        return copy.deepcopy(self._predict(date_text))

def create_ridership_blueprint(model_path):
    from flask import Blueprint,request,jsonify
    predictor=RidershipPredictor(model_path)  # Once per application/worker, never per request.
    api=Blueprint('teduh_ridership',__name__,root_path=str(Path(__file__).resolve().parent))
    @api.get('/ridership')
    def ridership():
        day=request.args.get('date','')
        try:result=predictor.predict(day)
        except (ValueError,TypeError):return jsonify(error='Supply a valid date as YYYY-MM-DD.'),400
        return jsonify(result),200
    return api
