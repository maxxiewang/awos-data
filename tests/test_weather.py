import unittest
from datetime import datetime
from unittest.mock import patch

from server.weather import BEIJING, Weather


class WeatherTest(unittest.TestCase):
    def setUp(self):
        self.weather = Weather()
        self.weather.base = 'http://next-app:3000'
        self.day = datetime.now(BEIJING).date().isoformat()

    @patch('server.weather.read_json')
    def test_models_city_date_and_cache(self, read):
        read.return_value = dict(success=True, date=self.day, cityId=8, models=[
            dict(key='ecmwf_ifs', points=[
                dict(time=self.day+'T13:00', temperature=0),
                dict(time='2001-01-01T00:00', temperature=19),
                dict(time=self.day+'T14:00', temperature=None)])])
        result = self.weather.get('ZGSZ', 'nwp')
        self.assertEqual(self.weather.get('ZGSZ', 'nwp'), result)
        read.assert_called_once_with('http://next-app:3000/api/weather-dashboard/nwp?cityId=8')
        stamp = datetime.fromisoformat(self.day+'T13:00+08:00').timestamp()
        self.assertEqual(result['curves'], {'ecmwf_ifs': [(stamp * 1000, 0)]})
        self.assertEqual(self.weather.get('ZSPD', 'nwp')['status'], 'unavailable')

    @patch('server.weather.read_json')
    def test_metar_refresh_and_partial_failure(self, read):
        read.side_effect = [TimeoutError(), {'needsRefresh': True},
                            {'rows': [dict(observedAtLocal=self.day+' 10:30', tempC=11)]}]
        self.assertEqual(self.weather.get('ZHHH', 'nwp')['status'], 'unavailable')
        result = self.weather.get('ZHHH', 'metar')
        self.assertEqual(result['curves']['metar'][0][1], 11)
        self.assertTrue(read.call_args.args[0].endswith('cityId=10&date='+self.day+'&refresh=1'))

    def test_optional_and_limited(self):
        self.weather.base = ''
        self.assertEqual(self.weather.get('ZSPD', 'metar')['status'], 'disabled')
        with self.assertRaises(ValueError):
            self.weather.get('ZSPD', 'other')
