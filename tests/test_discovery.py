"""LAN recovery must not mistake stale ARP entries for reachable cameras."""
import importlib.util,json,unittest
from pathlib import Path
from unittest.mock import patch,MagicMock
spec=importlib.util.spec_from_file_location('discovery',Path(__file__).resolve().parents[1]/'scripts/discover-lan.py')
discovery=importlib.util.module_from_spec(spec);spec.loader.exec_module(discovery)
class DiscoveryTests(unittest.TestCase):
    def test_only_rtsp_reachable_neighbors_are_published(self):
        neighbors=[{'dst':'192.168.88.9','lladdr':'aa:bb:cc:dd:ee:02','state':['REACHABLE']},
                   {'dst':'192.168.88.8','lladdr':'aa:bb:cc:dd:ee:04','state':['STALE']},
                   {'dst':'192.168.88.7','lladdr':'aa:bb:cc:dd:ee:06','state':['FAILED']}]
        def connect(address,timeout):
            if address[0] in ('192.168.88.9','192.168.88.7'):return MagicMock()
            raise OSError('offline')
        with patch.object(discovery.socket,'create_connection',side_effect=connect),patch.object(discovery.subprocess,'check_output',side_effect=[json.dumps([{'dev':'eth0'}]),json.dumps(neighbors)]):
            result=discovery.snapshot('192.168.88')
        self.assertEqual(result['neighbors'],{'192.168.88.9':'aa:bb:cc:dd:ee:02'})
        self.assertTrue(result['verified_rtsp'])

    def test_routed_network_does_not_claim_remote_macs(self):
        with patch.object(discovery.subprocess,'check_output',return_value=json.dumps([{'gateway':'10.0.0.1'}])),patch.object(discovery.socket,'create_connection') as connect:
            result=discovery.snapshot('192.168.88')
        connect.assert_not_called();self.assertEqual(result['neighbors'],{})
        self.assertNotIn('verified_rtsp',result)

    def test_public_subnet_is_rejected(self):
        with self.assertRaises(ValueError):discovery.snapshot('8.8.8')
if __name__=='__main__':unittest.main()
