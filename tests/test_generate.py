import json
import gzip
from datetime import date,timedelta
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import patch
import xml.etree.ElementTree as ET
sys.path.insert(0,str(Path(__file__).resolve().parents[1]/"scripts"))
import generate as g

class ProfileTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.as_of,cls.days=g.fixture(g.ROOT/"fixtures/sample.json")
        cls.files=g.outputs(cls.days,cls.as_of)
    def test_fixture_totals(self):
        visible,total,last,streak,incomplete=g.summary(self.days,self.as_of)
        self.assertEqual(len(visible),30)
        self.assertEqual(total,100)
        self.assertEqual(last,date(2026,12,27))
        self.assertEqual(streak,9)
        self.assertFalse(incomplete)
        self.assertEqual(list(g.ranks(visible).items()),[(date(2026,12,25),1),(date(2026,12,24),2),(date(2026,12,20),3)])
    def test_rendered_buildings_and_tiles_match(self):
        r=g.validate_svg(self.files["activity-dark.svg"])
        dates=[e for e in r.iter() if e.get("id","").startswith("day-")]
        tiles=[e for e in r.iter() if e.get("id","").startswith("tile-")]
        self.assertEqual(len(dates),30)
        self.assertEqual(len(tiles),30)
        for b,t in zip(dates,tiles):
            self.assertEqual(b.get("data-date"),t.get("data-date"))
            self.assertEqual(b.get("data-count"),t.get("data-count"))
            self.assertEqual(b.get("data-rank"),t.get("data-rank"))
        self.assertEqual(sum(int(e.get("data-count")) for e in tiles),100)
    def test_calendar_and_summary_show_snapshot_dates(self):
        def glyphs(label):
            return [use.get("href") for use in label if use.get("href")]

        for last in (date(2026,12,27), self.as_of):
            with self.subTest(last=last):
                days = dict(self.days)
                days[self.as_of] = int(last == self.as_of)
                root = g.xml(g.activity_svg(days, self.as_of))
                calendar = root.find(f".//{g.tag('g')}[@id='activity-calendar']")
                summary = root.find(f".//{g.tag('g')}[@id='activity-summary']")
                labels = [glyphs(label) for label in calendar.findall(g.tag("g"))]
                self.assertIn(glyphs(g.xml(g.pixel_text("2026-12-28", 0, 0))), labels)
                self.assertNotIn(glyphs(g.xml(g.pixel_text("TODAY", 0, 0))), labels)
                self.assertEqual(
                    [glyphs(label) for label in summary.findall(g.tag("g"))[:2]],
                    [glyphs(g.xml(g.pixel_text(text, 0, 0)))
                     for text in ("AS OF 2026-12-28", f"last contribution {last}")],
                )
    def test_all_outputs_valid_and_deterministic(self):
        for name,svg in self.files.items():
            g.validate_svg(svg)
            if "static" in name:
                self.assertNotIn("<style>",svg)
        self.assertEqual(self.files,g.outputs(self.days,self.as_of))
    def test_zero_and_sparse_month(self):
        empty={d:0 for d in self.days}
        visible,total,last,streak,_=g.summary(empty,self.as_of)
        self.assertEqual((total,last,streak),(0,None,0))
        self.assertEqual(g.ranks(visible),{})
        g.validate_svg(g.activity_svg(empty,self.as_of))
        empty[self.as_of]=3
        r=g.validate_svg(g.activity_svg(empty,self.as_of))
        self.assertEqual(len([e for e in r.iter() if e.get("id","").startswith("day-") and e.get("data-rank")]),1)
    def test_ties_are_stable_and_today_can_extend_streak(self):
        days={d:0 for d in self.days}
        for i in range(5):days[self.as_of-timedelta(days=i)]=10
        visible,_,_,streak,_=g.summary(days,self.as_of)
        self.assertEqual(streak,5)
        self.assertEqual(list(g.ranks(visible)),[self.as_of-timedelta(days=i) for i in (4,3,2)])
    def test_streak_boundary_and_large_counts(self):
        days={d:1 for d in self.days}
        self.assertEqual(g.summary(days,self.as_of)[3:],(365,True))
        days[self.as_of]=100000
        g.validate_svg(g.activity_svg(days,self.as_of))
        heights=[g.tower_height(n,100000) for n in (0,1,10,100,1000,10000,100000)]
        self.assertEqual(heights,sorted(heights))
        self.assertLessEqual(heights[-1],262)
    def test_all_month_labels(self):
        for month in range(1,13):
            end=date(2026,month,15);days={end-timedelta(days=i):i%6 for i in range(30)}
            g.validate_svg(g.activity_svg(days,end))
    def test_missing_or_invalid_input_is_rejected(self):
        with self.assertRaises(ValueError):g.validate_days([],self.as_of)
        with self.assertRaises(ValueError):g.validate_days([{"date":str(self.as_of),"count":True}],self.as_of)
        with self.assertRaises(ValueError):g.validate_days([{"date":str(self.as_of),"count":-1}],self.as_of)
        with self.assertRaises(ValueError):g.validate_days([{"date":str(self.as_of),"count":1},{"date":str(self.as_of),"count":2}],self.as_of)
    def test_mock_graphql_response(self):
        rows=[{"date":str(d),"contributionCount":n} for d,n in self.days.items()]
        response={"data":{"user":{"contributionsCollection":{"contributionCalendar":{"weeks":[{"contributionDays":rows}]}}}}}
        class MockResponse:
            def __enter__(self):return self
            def __exit__(self,*args):pass
            def read(self):return json.dumps(response).encode()
        with patch("urllib.request.urlopen",return_value=MockResponse()) as call:
            result=g.fetch_activity("example","fake-test-token",self.as_of)
            self.assertEqual(result,self.days)
            req=call.call_args.args[0]
            self.assertEqual(req.full_url,"https://api.github.com/graphql")
            self.assertEqual(json.loads(req.data)["variables"]["login"],"example")
    def test_failed_fetch_does_not_replace_files(self):
        with tempfile.TemporaryDirectory() as tmp:
            p=Path(tmp)/"activity-dark.svg";p.write_text("old")
            with patch("generate.fetch_activity",side_effect=RuntimeError("mock failed")):
                self.assertEqual(g.main(["--out",tmp,"--username","example"]),1)
            self.assertEqual(p.read_text(),"old")
    def test_motion_and_rendering_budget(self):
        svg=self.files["profile.svg"]
        self.assertNotIn("about-typing",svg)
        self.assertNotIn("about-study-typing",svg)
        for cls in ("about-rain","about-water","about-smoke","about-cat-blink",
                    "about-light","activity-rain","activity-flight-r","activity-flight-l",
                    "activity-flight-far","activity-beacons"):
            self.assertIn(f'class="{cls}"',svg)
        self.assertIn("prefers-reduced-motion:reduce",svg)
        self.assertNotIn("<filter",svg)
        self.assertLessEqual(sum(1 for e in g.xml(svg).iter() if e.get("class")),12)
        self.assertLess(len(gzip.compress(svg.encode())),240000)
        dense=g.activity_svg({d:100 for d in self.days},self.as_of)
        self.assertLess(len(gzip.compress(dense.encode())),65000)
        r=g.validate_svg(dense)
        self.assertEqual(len([e for e in r.iter() if e.get("data-height")]),30)

    def test_crisp_floor_rows_reuse_geometry_without_changing_day_height(self):
        root=g.validate_svg(self.files["activity-dark.svg"])
        self.assertEqual(sum(1 for e in root.iter() if e.get("id","").startswith("activity-material-")),4)
        rows=[e for e in root.iter() if e.get("id","").startswith("activity-window-row-")]
        self.assertTrue(rows)
        days=[e for e in root.iter() if e.get("data-height") is not None]
        peak=max(int(e.get("data-count")) for e in days)
        for e in days:
            n=int(e.get("data-count"))
            self.assertEqual(int(e.get("data-height")),g.tower_height(n,peak))
            if n:
                facade=next(c for c in e if c.get("id","").startswith("activity-facade-"))
                self.assertEqual(facade.get("shape-rendering"),"crispEdges")
                refs=[u.get("href","") for u in facade.iter() if u.tag==g.tag("use")]
                self.assertTrue(refs)
                self.assertTrue(all(v.startswith("#activity-window-row-") for v in refs))
                self.assertFalse(any(c.tag==g.tag("pattern") for c in facade.iter()))
        dense=g.activity_svg({d:100 for d in self.days},self.as_of)
        g.validate_svg(dense)

    def test_blue_only(self):
        svg=g.activity_svg(self.days,self.as_of,rank_colors=False)
        self.assertNotIn('data-rank=',svg)
        g.validate_svg(svg)

if __name__=="__main__":unittest.main()
