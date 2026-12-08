import os
import sys
import unittest

sys.path.insert(0, 'tests/fakenvda')
import setup_fake  # noqa: E402, F401
sys.path.insert(0, 'addon/globalPlugins')

from nepaliReader import problemReporter  # noqa: E402


class TestProblemReporter(unittest.TestCase):
	def setUp(self):
		problemReporter._RECENT.clear()

	def test_record_and_build_report(self):
		problemReporter.record(
			app='winword',
			title='book.docx - Word',
			isPdf=False,
			fontNames=['Preeti'],
			mode='auto',
			raw="g]kfn",
			readAs="नेपाल",
		)
		problemReporter.record(
			app='chrome',
			title='act.pdf - Chrome',
			isPdf=True,
			pdfStatus='ready',
			pdfFonts=['BCDFEE+Preeti', 'Kalimati'],
			mode='auto',
			raw="k|.;.",
			readAs="प्र।स।",
		)
		rep = problemReporter.buildReport(
			userNote='Abbreviation paused',
			confDict={'mode': 'auto', 'encoding': 'preeti'},
			enabled=True,
		)
		self.assertIn('Abbreviation paused', rep)
		self.assertIn('winword', rep)
		self.assertIn('Preeti', rep)
		self.assertIn('BCDFEE+Preeti', rep)
		self.assertIn('नेपाल', rep)
		self.assertIn('प्र।स।', rep)

	def test_record_spoken_updates_final_output(self):
		problemReporter.record(app='chrome', title='doc.pdf', raw='abc', readAs='प्र।स।')
		problemReporter.recordSpoken('प्र।स।', 'प्र.स.', app='chrome', title='doc.pdf')
		entries = problemReporter.recentEntries()
		self.assertEqual(len(entries), 1)
		self.assertEqual(entries[0]['readAs'], 'प्र.स.')

	def test_submit_online_and_offline(self):
		problemReporter.record(app='chrome', title='test.pdf', raw='abc', readAs='नेपाल')
		posted = []
		copied = []
		msgs = []
		ok, _rep = problemReporter.submitReport(
			userNote='Wrong output',
			postFn=lambda r: posted.append(r),
			copyFn=lambda t: copied.append(t),
			notifyFn=lambda m: msgs.append(m),
		)
		self.assertTrue(ok)
		self.assertEqual(len(posted), 1)
		self.assertIn('Wrong output', posted[0])
		self.assertEqual(len(copied), 1)
		self.assertIn('Report has been submitted', msgs[0])

		def fail_post(_r):
			raise OSError('offline')

		msgs.clear()
		ok2, _rep2 = problemReporter.submitReport(
			postFn=fail_post,
			notifyFn=lambda m: msgs.append(m),
		)
		self.assertFalse(ok2)
		self.assertIn('offline', msgs[0].lower())


if __name__ == '__main__':
	unittest.main()
