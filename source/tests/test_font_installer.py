import os
import shutil
import sys
import tempfile
import unittest

sys.path.insert(0, 'tests/fakenvda')
import setup_fake  # noqa: E402, F401
sys.path.insert(0, 'addon/globalPlugins')

from nepaliReader import fontInstaller  # noqa: E402


class TestFontInstaller(unittest.TestCase):
	def setUp(self):
		self.tmp = tempfile.mkdtemp(prefix='nr_fontinst_')
		self.src = os.path.join(self.tmp, 'bundled')
		self.sys_dir = os.path.join(self.tmp, 'sys_fonts')
		self.user_dir = os.path.join(self.tmp, 'user_fonts')
		os.makedirs(self.src)
		os.makedirs(self.sys_dir)
		os.makedirs(self.user_dir)

	def tearDown(self):
		shutil.rmtree(self.tmp, ignore_errors=True)

	def test_empty_bundled_dir_is_noop(self):
		reg_calls = []
		not_calls = []
		got = fontInstaller.ensureInstalled(
			src_dir=self.src,
			sys_dir=self.sys_dir,
			user_dir=self.user_dir,
			register_fn=lambda n, p: reg_calls.append((n, p)),
			notify_fn=lambda ps: not_calls.append(ps),
		)
		self.assertEqual(got, [])
		self.assertEqual(reg_calls, [])
		self.assertEqual(not_calls, [])

	def test_installs_only_missing_fonts(self):
		with open(os.path.join(self.src, 'Preeti.ttf'), 'wb') as f:
			f.write(b'FAKE_TTF_DATA')
		with open(os.path.join(self.src, 'Kalimati.otf'), 'wb') as f:
			f.write(b'FAKE_OTF_DATA')
		with open(os.path.join(self.src, 'README.txt'), 'w', encoding='utf-8') as f:
			f.write('ignore me')
		# Pretend Preeti.ttf is already installed in system Fonts (case-insensitive)
		with open(os.path.join(self.sys_dir, 'preeti.ttf'), 'wb') as f:
			f.write(b'EXISTING')

		reg_calls = []
		not_calls = []
		got = fontInstaller.ensureInstalled(
			src_dir=self.src,
			sys_dir=self.sys_dir,
			user_dir=self.user_dir,
			register_fn=lambda n, p: reg_calls.append((n, p)),
			notify_fn=lambda ps: not_calls.append(ps),
		)
		self.assertEqual(got, ['Kalimati.otf'])
		self.assertTrue(os.path.isfile(os.path.join(self.user_dir, 'Kalimati.otf')))
		self.assertFalse(os.path.exists(os.path.join(self.user_dir, 'Preeti.ttf')))
		self.assertEqual(reg_calls, [('Kalimati (OpenType)', os.path.join(self.user_dir, 'Kalimati.otf'))])
		self.assertEqual(not_calls, [[os.path.join(self.user_dir, 'Kalimati.otf')]])

		# Second run on next restart: everything already installed -> noop
		reg_calls.clear()
		not_calls.clear()
		got2 = fontInstaller.ensureInstalled(
			src_dir=self.src,
			sys_dir=self.sys_dir,
			user_dir=self.user_dir,
			register_fn=lambda n, p: reg_calls.append((n, p)),
			notify_fn=lambda ps: not_calls.append(ps),
		)
		self.assertEqual(got2, [])
		self.assertEqual(reg_calls, [])
		self.assertEqual(not_calls, [])


if __name__ == '__main__':
	unittest.main()
