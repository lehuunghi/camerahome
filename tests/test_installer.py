import importlib.util,json,os,stat,tempfile,unittest
from pathlib import Path
module=Path(__file__).resolve().parents[1]/'deploy/setup.py'
if not module.exists():module=Path('/deploy/setup.py')
spec=importlib.util.spec_from_file_location('installer_setup',module);setup=importlib.util.module_from_spec(spec);spec.loader.exec_module(setup)
class InstallerTests(unittest.TestCase):
    def setUp(self):
        self.temp=tempfile.TemporaryDirectory();self.root=Path(self.temp.name);self.repo=self.root/'opt/camerahome';(self.repo/'deploy').mkdir(parents=True)
    def tearDown(self):self.temp.cleanup()
    def prepare(self,**kwargs):return setup.prepare(self.root,self.repo,'camera.example.com','192.168.88',8180,**kwargs)
    def test_fresh_install_generates_private_auth_and_local_only_defaults(self):
        self.prepare(password='test-only-password');auth=self.root/'opt/camerahome-auth';data=self.root/'opt/camerahome-data'
        users=(auth/'users').read_text();self.assertTrue(users.startswith('admin:$6$'));self.assertNotIn('test-only-password',users)
        self.assertEqual(stat.S_IMODE((auth/'proxy-token').stat().st_mode),0o600);self.assertEqual(stat.S_IMODE(data.stat().st_mode),0o700)
        self.assertIn((auth/'proxy-token').read_text().strip(),(auth/'proxy-headers.conf').read_text());self.assertNotIn((auth/'proxy-token').read_text().strip(),(data/'aapanel-proxy.conf').read_text())
        policy=json.loads((data/'cloud-policy.json').read_text());self.assertTrue(policy['local_enabled']);self.assertFalse(policy['drive_enabled']);self.assertFalse(policy['r2_enabled']);self.assertEqual(policy['local_retention_seconds'],7*86400)
        self.assertEqual(json.loads((self.root/'opt/frigate/config/config.yml').read_text())['cameras'],{})
        self.assertIn('PUBLIC_ORIGIN=https://camera.example.com',(self.repo/'deploy/.env').read_text())
    def test_rerun_preserves_password_camera_cloud_keys_and_switches(self):
        self.prepare(password='test-only-password');auth=self.root/'opt/camerahome-auth';data=self.root/'opt/camerahome-data';config=self.root/'opt/frigate/config/config.yml'
        config.write_text('# existing private RTSP configuration\ncameras: {}\n');(data/'drive.conf').write_text('private oauth config');(data/'cloud-policy.json').write_text('{"local_enabled":false,"drive_enabled":true,"r2_enabled":false}')
        (self.repo/'deploy/.env').write_text('GO2RTC_IMAGE=vendor/go2rtc@sha256:pinned\n')
        keep=[auth/'users',auth/'proxy-token',data/'drive.conf',data/'cloud-policy.json',config];before={str(p):p.read_bytes() for p in keep}
        self.prepare(password=None)
        self.assertEqual(before,{str(p):p.read_bytes() for p in keep});self.assertIn('sha256:pinned',(self.repo/'deploy/.env').read_text())
    def test_invalid_values_fail_before_writing_any_credentials(self):
        for domain,subnet,port in [('https://example.com','192.168.88',8180),('example.com;bad','192.168.88',8180),('example.com','8.8.8',8180),('example.com','192.168.88',80)]:
            with self.assertRaises(ValueError):setup.prepare(self.root,self.repo,domain,subnet,port,'test-only-password')
        self.assertFalse((self.root/'opt/camerahome-auth/users').exists())
    def test_short_password_never_creates_a_login(self):
        with self.assertRaises(ValueError):self.prepare(password='12345')
        self.assertFalse((self.root/'opt/camerahome-auth/users').exists())
    def test_oversized_unicode_password_is_rejected_like_login_api(self):
        with self.assertRaises(ValueError):self.prepare(password='ế'*60)
        self.assertFalse((self.root/'opt/camerahome-auth/users').exists())
    def test_symlink_credentials_are_not_overwritten(self):
        auth=self.root/'opt/camerahome-auth';auth.mkdir(parents=True);outside=self.root/'outside';outside.write_text('do not replace');(auth/'users').symlink_to(outside)
        with self.assertRaises(ValueError):self.prepare(password='test-only-password')
        self.assertEqual(outside.read_text(),'do not replace')

class UpgradeEnvironmentTests(unittest.TestCase):
    def test_old_host_recovers_public_settings_without_copying_secrets(self):
        file=Path(__file__).resolve().parents[1]/'deploy/upgrade_env.py'
        if not file.exists():file=Path('/deploy/upgrade_env.py')
        spec=importlib.util.spec_from_file_location('upgrade_env',file);module=importlib.util.module_from_spec(spec);spec.loader.exec_module(module)
        with tempfile.TemporaryDirectory() as folder:
            env=Path(folder)/'.env';env.write_text('GO2RTC_IMAGE=pinned\n')
            module.recover(env,lambda:{'Config':{'Env':['PUBLIC_ORIGIN=https://camera.example.com','CAMERA_SUBNET=192.168.88','PRIVATE_TOKEN=never-copy']},'NetworkSettings':{'Ports':{'8080/tcp':[{'HostPort':'8181'}]}}})
            value=env.read_text();self.assertIn('CAMERAHOME_PORT=8181',value);self.assertIn('PUBLIC_ORIGIN=https://camera.example.com',value);self.assertNotIn('PRIVATE_TOKEN',value)
            module.recover(env,lambda:(_ for _ in ()).throw(AssertionError('must not inspect when configured')))
