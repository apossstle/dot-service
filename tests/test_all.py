import sys
import os
import json
import unittest
import io
import random
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from geometry.types import Point, Ring, Polygon, MultiPolygon, geometry_from_geojson
from geometry.algorithms import (
    ray_casting, winding_number, polygon_contains, multipolygon_contains,
    geometry_contains, PointLocation, bbox_contains_point
)
from geometry.index import BoundingBoxIndex, GridIndex
from geometry.rtree_index import RTreeIndex
from geometry.wkt import parse_wkt, to_wkt
from geometry import ops
from storage_test_support import configure_test_repository, test_storage_mode as storage_mode
from api import server as api_server
from api.server import PolygonServiceHandler


def make_square(x0=0, y0=0, x1=1, y1=1) -> Polygon:
    ring = Ring(points=[
        Point(x0, y0), Point(x1, y0),
        Point(x1, y1), Point(x0, y1)
    ])
    return Polygon(exterior=ring)


def make_square_with_hole() -> Polygon:
    exterior = Ring(points=[
        Point(0, 0), Point(4, 0),
        Point(4, 4), Point(0, 4)
    ])
    hole = Ring(points=[
        Point(1, 1), Point(3, 1),
        Point(3, 3), Point(1, 3)
    ])
    return Polygon(exterior=exterior, holes=[hole])


class TestPointClass(unittest.TestCase):

    def test_create_point(self):
        p = Point(1.5, 2.5)
        self.assertEqual(p.x, 1.5)
        self.assertEqual(p.y, 2.5)

    def test_point_from_list(self):
        p = Point.from_list([3.0, 4.0])
        self.assertEqual(p.x, 3.0)
        self.assertEqual(p.y, 4.0)

    def test_point_to_list(self):
        p = Point(1.0, 2.0)
        self.assertEqual(p.to_list(), [1.0, 2.0])

    def test_point_equality(self):
        self.assertEqual(Point(1.0, 2.0), Point(1.0, 2.0))
        self.assertNotEqual(Point(1.0, 2.0), Point(1.0, 3.0))

    def test_invalid_coords(self):
        with self.assertRaises(ValueError):
            Point.from_list([1.0])


class TestRingClass(unittest.TestCase):

    def test_create_from_coords(self):
        ring = Ring.from_coords([[0,0],[1,0],[1,1],[0,1],[0,0]])
        self.assertEqual(len(ring), 4)

    def test_too_few_points(self):
        with self.assertRaises(ValueError):
            Ring.from_coords([[0,0],[1,0],[0,0]])

    def test_bounding_box(self):
        ring = Ring(points=[Point(1,2), Point(3,2), Point(3,5), Point(1,5)])
        bbox = ring.bounding_box()
        self.assertEqual(bbox, (1, 2, 3, 5))

    def test_to_coords_closes_ring(self):
        ring = Ring(points=[Point(0,0), Point(1,0), Point(1,1)])
        coords = ring.to_coords()
        self.assertEqual(coords[0], coords[-1])


class TestPolygonClass(unittest.TestCase):

    def test_geojson_roundtrip(self):
        original = make_square()
        geojson = original.to_geojson()
        restored = Polygon.from_geojson(geojson)

        self.assertEqual(len(original.exterior), len(restored.exterior))
        for orig_pt, rest_pt in zip(original.exterior.points, restored.exterior.points):
            self.assertAlmostEqual(orig_pt.x, rest_pt.x)
            self.assertAlmostEqual(orig_pt.y, rest_pt.y)

    def test_polygon_with_holes(self):
        poly = make_square_with_hole()
        self.assertTrue(poly.has_holes())
        self.assertEqual(len(poly.holes), 1)

    def test_invalid_type(self):
        with self.assertRaises(ValueError):
            Polygon.from_geojson({"type": "Point", "coordinates": [0, 0]})

    def test_feature_wrapper(self):
        feature = {
            "type": "Feature",
            "geometry": {
                "type": "Polygon",
                "coordinates": [[[0,0],[1,0],[1,1],[0,1],[0,0]]]
            }
        }
        poly = Polygon.from_geojson(feature)
        self.assertEqual(len(poly.exterior), 4)


class _AlgorithmMixin:

    def _check(self, point: Point, ring: Ring) -> PointLocation:
        raise NotImplementedError

    def setUp(self):
        self.square = make_square(0, 0, 4, 4)
        self.ring = self.square.exterior

    def test_point_clearly_inside(self):
        result = self._check(Point(2, 2), self.ring)
        self.assertEqual(result, PointLocation.INSIDE)

    def test_point_clearly_outside(self):
        result = self._check(Point(10, 10), self.ring)
        self.assertEqual(result, PointLocation.OUTSIDE)

    def test_point_outside_negative(self):
        result = self._check(Point(-1, 2), self.ring)
        self.assertEqual(result, PointLocation.OUTSIDE)

    def test_point_on_edge(self):
        result = self._check(Point(2, 0), self.ring)
        self.assertEqual(result, PointLocation.ON_BOUNDARY)

    def test_point_on_vertex(self):
        result = self._check(Point(0, 0), self.ring)
        self.assertEqual(result, PointLocation.ON_BOUNDARY)

    def test_point_on_top_edge(self):
        result = self._check(Point(2, 4), self.ring)
        self.assertEqual(result, PointLocation.ON_BOUNDARY)

    def test_point_just_inside(self):
        result = self._check(Point(0.001, 0.001), self.ring)
        self.assertEqual(result, PointLocation.INSIDE)

    def test_point_just_outside(self):
        result = self._check(Point(-0.001, 2), self.ring)
        self.assertEqual(result, PointLocation.OUTSIDE)


class TestRayCasting(_AlgorithmMixin, unittest.TestCase):
    def _check(self, point, ring):
        return ray_casting(point, ring)


class TestWindingNumber(_AlgorithmMixin, unittest.TestCase):
    def _check(self, point, ring):
        return winding_number(point, ring)


class TestPolygonContains(unittest.TestCase):

    def setUp(self):
        self.square = make_square(0, 0, 4, 4)
        self.square_with_hole = make_square_with_hole()

    def test_inside_simple(self):
        result = polygon_contains(Point(2, 2), self.square)
        self.assertEqual(result, PointLocation.INSIDE)

    def test_outside_simple(self):
        result = polygon_contains(Point(5, 5), self.square)
        self.assertEqual(result, PointLocation.OUTSIDE)

    def test_inside_polygon_with_hole(self):
        result = polygon_contains(Point(0.5, 0.5), self.square_with_hole)
        self.assertEqual(result, PointLocation.INSIDE)

    def test_inside_hole(self):
        result = polygon_contains(Point(2, 2), self.square_with_hole)
        self.assertEqual(result, PointLocation.OUTSIDE)

    def test_on_outer_boundary(self):
        result = polygon_contains(Point(2, 0), self.square_with_hole)
        self.assertEqual(result, PointLocation.ON_BOUNDARY)

    def test_on_hole_boundary(self):
        result = polygon_contains(Point(2, 1), self.square_with_hole)
        self.assertEqual(result, PointLocation.ON_BOUNDARY)

    def test_both_algorithms_agree(self):
        test_points = [
            Point(2, 2), Point(0.5, 0.5), Point(5, 5),
            Point(2, 0), Point(0, 0), Point(2, 1)
        ]
        for p in test_points:
            rc = polygon_contains(p, self.square_with_hole, "ray_casting")
            wn = polygon_contains(p, self.square_with_hole, "winding_number")
            self.assertEqual(rc, wn, msg=f"point {p}")


class TestBboxContainsPoint(unittest.TestCase):

    def test_inside_bbox(self):
        self.assertTrue(bbox_contains_point((0, 0, 10, 10), Point(5, 5)))

    def test_outside_bbox(self):
        self.assertFalse(bbox_contains_point((0, 0, 10, 10), Point(15, 5)))

    def test_on_bbox_boundary(self):
        self.assertTrue(bbox_contains_point((0, 0, 10, 10), Point(0, 5)))
        self.assertTrue(bbox_contains_point((0, 0, 10, 10), Point(10, 10)))


class TestBoundingBoxIndex(unittest.TestCase):

    def setUp(self):
        self.index = BoundingBoxIndex()
        self.poly1 = make_square(0, 0, 5, 5)
        self.poly2 = make_square(10, 10, 20, 20)
        self.index.add("p1", self.poly1)
        self.index.add("p2", self.poly2)

    def test_point_in_first_polygon(self):
        candidates = self.index.candidates(Point(2, 2))
        self.assertIn("p1", candidates)
        self.assertNotIn("p2", candidates)

    def test_point_in_second_polygon(self):
        candidates = self.index.candidates(Point(15, 15))
        self.assertIn("p2", candidates)
        self.assertNotIn("p1", candidates)

    def test_point_outside_both(self):
        candidates = self.index.candidates(Point(50, 50))
        self.assertEqual(candidates, [])

    def test_remove(self):
        self.index.remove("p1")
        candidates = self.index.candidates(Point(2, 2))
        self.assertNotIn("p1", candidates)

    def test_update(self):
        new_poly = make_square(100, 100, 110, 110)
        self.index.update("p1", new_poly)
        self.assertEqual(self.index.candidates(Point(2, 2)), [])
        self.assertIn("p1", self.index.candidates(Point(105, 105)))


class TestGridIndex(unittest.TestCase):

    def setUp(self):
        self.index = GridIndex(cell_size=5.0)
        self.poly = make_square(0, 0, 4, 4)
        self.index.add("p1", self.poly)

    def test_finds_polygon(self):
        self.assertIn("p1", self.index.candidates(Point(2, 2)))

    def test_no_false_positive(self):
        candidates = self.index.candidates(Point(20, 20))
        self.assertNotIn("p1", candidates)

    def test_stats(self):
        stats = self.index.stats()
        self.assertEqual(stats["type"], "GridIndex")
        self.assertEqual(stats["polygon_count"], 1)

    def test_remove_clears_grid_cells(self):
        self.index.remove("p1")
        self.assertEqual(self.index.candidates(Point(2, 2)), [])
        self.assertEqual(self.index.stats()["occupied_cells"], 0)

    def test_update_relocates_polygon(self):
        new_poly = make_square(100, 100, 110, 110)
        self.index.update("p1", new_poly)
        self.assertEqual(self.index.candidates(Point(2, 2)), [])
        self.assertIn("p1", self.index.candidates(Point(105, 105)))


class TestRTreeIndex(unittest.TestCase):

    def setUp(self):
        self.index = RTreeIndex()
        self.index.add("p1", make_square(0, 0, 4, 4))

    def test_finds_polygon(self):
        self.assertIn("p1", self.index.candidates(Point(2, 2)))

    def test_no_false_positive(self):
        self.assertEqual(self.index.candidates(Point(20, 20)), [])

    def test_overlapping_polygons(self):
        self.index.add("p2", make_square(2, 2, 6, 6))
        self.assertEqual(set(self.index.candidates(Point(3, 3))), {"p1", "p2"})

    def test_point_on_bbox_edge(self):
        self.assertIn("p1", self.index.candidates(Point(4, 2)))
        self.assertIn("p1", self.index.candidates(Point(0, 0)))

    def test_remove_removes_from_index(self):
        self.index.remove("p1")
        self.assertEqual(self.index.candidates(Point(2, 2)), [])

    def test_remove_nonexistent_is_safe(self):
        self.index.remove("missing")
        self.assertEqual(self.index.size(), 1)

    def test_update_moves_polygon(self):
        self.index.update("p1", make_square(100, 100, 110, 110))
        self.assertEqual(self.index.candidates(Point(2, 2)), [])
        self.assertIn("p1", self.index.candidates(Point(105, 105)))
        self.assertEqual(self.index.size(), 1)

    def test_readd_after_remove(self):
        self.index.remove("p1")
        self.index.add("p1", make_square(10, 10, 12, 12))
        self.assertEqual(self.index.candidates(Point(11, 11)), ["p1"])
        self.assertEqual(self.index.candidates(Point(2, 2)), [])

    def test_size_reflects_count(self):
        self.index.add("p2", make_square(10, 10, 12, 12))
        self.index.add("p3", make_square(20, 20, 22, 22))
        self.assertEqual(self.index.size(), 3)

    def test_stats_type(self):
        stats = self.index.stats()
        self.assertEqual(stats["type"], "RTreeIndex")
        self.assertEqual(stats["polygon_count"], 1)


class TestIndexesAgree(unittest.TestCase):

    def test_grid_and_rtree_return_same_candidates(self):
        rng = random.Random(42)
        grid = GridIndex(cell_size=10.0)
        rtree = RTreeIndex()
        for i in range(50):
            x0 = rng.uniform(0, 90)
            y0 = rng.uniform(0, 90)
            poly = make_square(x0, y0, x0 + rng.uniform(1, 30), y0 + rng.uniform(1, 30))
            grid.add(f"p{i}", poly)
            rtree.add(f"p{i}", poly)

        for _ in range(1000):
            p = Point(rng.uniform(0, 120), rng.uniform(0, 120))
            g = set(grid.candidates(p))
            r = set(rtree.candidates(p))
            if g != r:
                self.fail(f"indexes disagree at ({p.x}, {p.y}): grid={sorted(g)} rtree={sorted(r)}")

    def test_agree_after_remove_and_update(self):
        rng = random.Random(7)
        grid = GridIndex(cell_size=10.0)
        rtree = RTreeIndex()
        for i in range(30):
            x0, y0 = rng.uniform(0, 90), rng.uniform(0, 90)
            poly = make_square(x0, y0, x0 + 10, y0 + 10)
            grid.add(f"p{i}", poly)
            rtree.add(f"p{i}", poly)
        for i in range(0, 30, 3):
            grid.remove(f"p{i}")
            rtree.remove(f"p{i}")
        for i in range(1, 30, 3):
            x0, y0 = rng.uniform(0, 90), rng.uniform(0, 90)
            poly = make_square(x0, y0, x0 + 5, y0 + 5)
            grid.update(f"p{i}", poly)
            rtree.update(f"p{i}", poly)

        self.assertEqual(grid.size(), rtree.size())
        for _ in range(1000):
            p = Point(rng.uniform(0, 100), rng.uniform(0, 100))
            g = set(grid.candidates(p))
            r = set(rtree.candidates(p))
            if g != r:
                self.fail(f"indexes disagree at ({p.x}, {p.y}): grid={sorted(g)} rtree={sorted(r)}")


class TestMultiPolygon(unittest.TestCase):

    def setUp(self):
        self.mp = MultiPolygon(polygons=[
            make_square(0, 0, 4, 4),
            make_square(10, 10, 14, 14),
        ])

    def test_geojson_roundtrip(self):
        gj = self.mp.to_geojson()
        self.assertEqual(gj["type"], "MultiPolygon")
        restored = MultiPolygon.from_geojson(gj)
        self.assertEqual(len(restored), 2)

    def test_bounding_box_covers_all_parts(self):
        bbox = self.mp.bounding_box()
        self.assertEqual(bbox, (0, 0, 14, 14))

    def test_point_in_first_part(self):
        result = multipolygon_contains(Point(2, 2), self.mp)
        self.assertEqual(result, PointLocation.INSIDE)

    def test_point_in_second_part(self):
        result = multipolygon_contains(Point(12, 12), self.mp)
        self.assertEqual(result, PointLocation.INSIDE)

    def test_point_between_parts(self):
        result = multipolygon_contains(Point(7, 7), self.mp)
        self.assertEqual(result, PointLocation.OUTSIDE)

    def test_geometry_dispatch(self):
        self.assertEqual(geometry_contains(Point(2, 2), self.mp), PointLocation.INSIDE)
        self.assertEqual(geometry_contains(Point(50, 50), self.mp), PointLocation.OUTSIDE)

    def test_geometry_from_geojson_dispatch(self):
        poly_gj = {"type": "Polygon", "coordinates": [[[0,0],[1,0],[1,1],[0,1],[0,0]]]}
        self.assertIsInstance(geometry_from_geojson(poly_gj), Polygon)
        self.assertIsInstance(geometry_from_geojson(self.mp.to_geojson()), MultiPolygon)

    def test_unsupported_type_rejected(self):
        with self.assertRaises(ValueError):
            geometry_from_geojson({"type": "Point", "coordinates": [0, 0]})


class TestWKT(unittest.TestCase):

    def test_parse_simple_polygon(self):
        geom = parse_wkt("POLYGON ((0 0, 10 0, 10 10, 0 10, 0 0))")
        self.assertIsInstance(geom, Polygon)
        self.assertEqual(len(geom.exterior), 4)
        self.assertFalse(geom.has_holes())

    def test_parse_polygon_with_hole(self):
        wkt = "POLYGON ((0 0, 20 0, 20 20, 0 20, 0 0), (5 5, 15 5, 15 15, 5 15, 5 5))"
        geom = parse_wkt(wkt)
        self.assertTrue(geom.has_holes())
        self.assertEqual(len(geom.holes), 1)

    def test_parse_multipolygon(self):
        wkt = "MULTIPOLYGON (((0 0, 1 0, 1 1, 0 1, 0 0)), ((10 10, 11 10, 11 11, 10 11, 10 10)))"
        geom = parse_wkt(wkt)
        self.assertIsInstance(geom, MultiPolygon)
        self.assertEqual(len(geom), 2)

    def test_parse_floats_and_negatives(self):
        geom = parse_wkt("POLYGON ((-1.5 0, 2.5 0, 1.0 3.5, -1.5 0))")
        self.assertIsInstance(geom, Polygon)
        self.assertEqual(geom.exterior.points[0], Point(-1.5, 0))

    def test_invalid_wkt_raises(self):
        with self.assertRaises(ValueError):
            parse_wkt("CIRCLE (0 0 10)")

    def test_unbalanced_parens_raises(self):
        with self.assertRaises(ValueError):
            parse_wkt("POLYGON ((0 0, 1 0, 1 1, 0 0")

    def test_polygon_to_wkt_roundtrip(self):
        original = make_square(0, 0, 5, 5)
        wkt = to_wkt(original)
        restored = parse_wkt(wkt)
        self.assertEqual(len(original.exterior), len(restored.exterior))
        for o, r in zip(original.exterior.points, restored.exterior.points):
            self.assertAlmostEqual(o.x, r.x)
            self.assertAlmostEqual(o.y, r.y)

    def test_multipolygon_to_wkt_roundtrip(self):
        original = MultiPolygon(polygons=[
            make_square(0, 0, 1, 1),
            make_square(10, 10, 11, 11),
        ])
        restored = parse_wkt(to_wkt(original))
        self.assertEqual(len(original), len(restored))


class TestRepository(unittest.TestCase):

    def setUp(self):
        self.repo = configure_test_repository(self)
        self.poly = make_square(0, 0, 10, 10)

    def test_create_and_get(self):
        record = self.repo.create("test", self.poly, owner_id="user-a")
        fetched = self.repo.get(record.id)
        self.assertIsNotNone(fetched)
        self.assertEqual(fetched.name, "test")
        self.assertEqual(fetched.owner_id, "user-a")

    def test_get_nonexistent(self):
        result = self.repo.get("nonexistent-id")
        self.assertIsNone(result)

    def test_list_all(self):
        self.repo.create("poly1", make_square(0, 0, 5, 5), owner_id="user-a")
        self.repo.create("poly2", make_square(10, 10, 15, 15), owner_id="user-a")
        self.assertEqual(self.repo.count(), 2)
        self.assertEqual(len(self.repo.list_all()), 2)

    def test_list_by_owner(self):
        self.repo.create("mine", make_square(0, 0, 5, 5), owner_id="user-a")
        self.repo.create("theirs", make_square(10, 10, 15, 15), owner_id="user-b")
        self.assertEqual(len(self.repo.list_by_owner("user-a")), 1)
        self.assertEqual(self.repo.list_by_owner("user-a")[0].name, "mine")
        self.assertEqual(self.repo.count_by_owner("user-b"), 1)

    def test_update(self):
        record = self.repo.create("old name", self.poly, owner_id="user-a")
        updated = self.repo.update(record.id, name="new name")
        self.assertEqual(updated.name, "new name")
        self.assertEqual(self.repo.get(record.id).name, "new name")

    def test_delete(self):
        record = self.repo.create("to delete", self.poly, owner_id="user-a")
        result = self.repo.delete(record.id)
        self.assertTrue(result)
        self.assertIsNone(self.repo.get(record.id))

    def test_delete_nonexistent(self):
        result = self.repo.delete("no-such-id")
        self.assertFalse(result)

    def test_find_containing_point_inside(self):
        self.repo.create("big square", make_square(0, 0, 10, 10), owner_id="user-a")
        results = self.repo.find_containing_point(Point(5, 5), owner_id="user-a")
        self.assertEqual(len(results), 1)
        self.assertEqual(results[0].name, "big square")

    def test_find_containing_point_outside(self):
        self.repo.create("square", make_square(0, 0, 10, 10), owner_id="user-a")
        results = self.repo.find_containing_point(Point(20, 20), owner_id="user-a")
        self.assertEqual(len(results), 0)

    def test_find_multiple_matching(self):
        self.repo.create("large", make_square(0, 0, 10, 10), owner_id="user-a")
        self.repo.create("small", make_square(3, 3, 7, 7), owner_id="user-a")
        results = self.repo.find_containing_point(Point(5, 5), owner_id="user-a")
        self.assertEqual(len(results), 2)

    def test_find_with_boundary_excluded(self):
        self.repo.create("square", make_square(0, 0, 10, 10), owner_id="user-a")
        results = self.repo.find_containing_point(
            Point(5, 0), owner_id="user-a", include_boundary=False
        )
        self.assertEqual(len(results), 0)

    def test_find_ignores_other_users(self):
        self.repo.create("mine", make_square(0, 0, 10, 10), owner_id="user-a")
        self.repo.create("theirs", make_square(0, 0, 10, 10), owner_id="user-b")
        results = self.repo.find_containing_point(Point(5, 5), owner_id="user-a")
        self.assertEqual(len(results), 1)
        self.assertEqual(results[0].name, "mine")

    def test_properties_stored(self):
        props = {"region": "Moscow", "zone": "A"}
        record = self.repo.create("zone", self.poly, owner_id="user-a", properties=props)
        self.assertEqual(self.repo.get(record.id).properties, props)

    def test_index_stats(self):
        self.repo.create("p1", make_square(0, 0, 5, 5), owner_id="user-a")
        stats = self.repo.index_stats()
        self.assertIn("polygon_count", stats)
        self.assertEqual(stats["polygon_count"], 1)


def area(geometry) -> float:
    return ops.to_shapely(geometry).area


class TestOperations(unittest.TestCase):

    def test_union_overlapping(self):
        result = ops.union([make_square(0, 0, 2, 2), make_square(1, 1, 3, 3)])
        self.assertIsInstance(result, Polygon)
        self.assertAlmostEqual(area(result), 7.0)

    def test_union_disjoint_gives_multipolygon(self):
        result = ops.union([make_square(0, 0, 1, 1), make_square(5, 5, 6, 6)])
        self.assertIsInstance(result, MultiPolygon)
        self.assertEqual(len(result.polygons), 2)
        self.assertAlmostEqual(area(result), 2.0)

    def test_union_touching_edge_merges(self):
        result = ops.union([make_square(0, 0, 1, 1), make_square(1, 0, 2, 1)])
        self.assertIsInstance(result, Polygon)
        self.assertAlmostEqual(area(result), 2.0)

    def test_union_nested_returns_outer(self):
        result = ops.union([make_square(0, 0, 4, 4), make_square(1, 1, 2, 2)])
        self.assertAlmostEqual(area(result), 16.0)
        self.assertEqual(result.bounding_box(), (0, 0, 4, 4))

    def test_union_three_polygons(self):
        result = ops.union([make_square(0, 0, 1, 1), make_square(1, 0, 2, 1), make_square(2, 0, 3, 1)])
        self.assertIsInstance(result, Polygon)
        self.assertAlmostEqual(area(result), 3.0)

    def test_intersection_overlapping(self):
        result = ops.intersection([make_square(0, 0, 2, 2), make_square(1, 1, 3, 3)])
        self.assertIsInstance(result, Polygon)
        self.assertAlmostEqual(area(result), 1.0)
        self.assertEqual(result.bounding_box(), (1, 1, 2, 2))

    def test_intersection_disjoint_is_none(self):
        self.assertIsNone(ops.intersection([make_square(0, 0, 1, 1), make_square(5, 5, 6, 6)]))

    def test_intersection_touching_edge_is_none(self):
        self.assertIsNone(ops.intersection([make_square(0, 0, 1, 1), make_square(1, 0, 2, 1)]))

    def test_intersection_touching_corner_is_none(self):
        self.assertIsNone(ops.intersection([make_square(0, 0, 1, 1), make_square(1, 1, 2, 2)]))

    def test_intersection_nested_returns_inner(self):
        result = ops.intersection([make_square(0, 0, 4, 4), make_square(1, 1, 2, 2)])
        self.assertAlmostEqual(area(result), 1.0)
        self.assertEqual(result.bounding_box(), (1, 1, 2, 2))

    def test_intersection_three_polygons(self):
        result = ops.intersection([make_square(0, 0, 2, 2), make_square(1, 1, 3, 3), make_square(1.5, 0, 2.5, 3)])
        self.assertAlmostEqual(area(result), 0.5)

    def test_difference_overlapping(self):
        result = ops.difference(make_square(0, 0, 2, 2), [make_square(1, 1, 3, 3)])
        self.assertAlmostEqual(area(result), 3.0)

    def test_difference_disjoint_keeps_base(self):
        result = ops.difference(make_square(0, 0, 2, 2), [make_square(5, 5, 6, 6)])
        self.assertAlmostEqual(area(result), 4.0)

    def test_difference_nested_creates_hole(self):
        result = ops.difference(make_square(0, 0, 4, 4), [make_square(1, 1, 3, 3)])
        self.assertIsInstance(result, Polygon)
        self.assertEqual(len(result.holes), 1)
        self.assertAlmostEqual(area(result), 12.0)

    def test_difference_fully_covered_is_none(self):
        self.assertIsNone(ops.difference(make_square(1, 1, 2, 2), [make_square(0, 0, 4, 4)]))

    def test_difference_splits_into_multipolygon(self):
        result = ops.difference(make_square(0, 0, 3, 1), [make_square(1, -1, 2, 2)])
        self.assertIsInstance(result, MultiPolygon)
        self.assertAlmostEqual(area(result), 2.0)

    def test_difference_several_subtrahends(self):
        result = ops.difference(make_square(0, 0, 4, 1), [make_square(0, 0, 1, 1), make_square(3, 0, 4, 1)])
        self.assertAlmostEqual(area(result), 2.0)
        self.assertEqual(result.bounding_box(), (1, 0, 3, 1))

    def test_buffer_positive_grows(self):
        result = ops.buffer(make_square(0, 0, 2, 2), 1)
        self.assertGreater(area(result), 4.0)
        self.assertEqual(result.bounding_box(), (-1, -1, 3, 3))

    def test_buffer_negative_shrinks(self):
        result = ops.buffer(make_square(0, 0, 4, 4), -1)
        self.assertAlmostEqual(area(result), 4.0)

    def test_buffer_negative_collapse_is_none(self):
        self.assertIsNone(ops.buffer(make_square(0, 0, 1, 1), -1))

    def test_buffer_zero_keeps_area(self):
        self.assertAlmostEqual(area(ops.buffer(make_square(0, 0, 2, 2), 0)), 4.0)

    def test_buffer_rejects_bad_distance(self):
        for bad in (None, "1", True, float("nan"), float("inf")):
            with self.subTest(distance=bad):
                with self.assertRaises(ValueError):
                    ops.buffer(make_square(), bad)

    def test_union_requires_two(self):
        with self.assertRaises(ValueError):
            ops.union([make_square()])

    def test_intersection_requires_two(self):
        with self.assertRaises(ValueError):
            ops.intersection([make_square()])

    def test_difference_requires_subtrahend(self):
        with self.assertRaises(ValueError):
            ops.difference(make_square(), [])

    def test_union_with_hole_fills_it(self):
        result = ops.union([make_square_with_hole(), make_square(1, 1, 3, 3)])
        self.assertIsInstance(result, Polygon)
        self.assertEqual(result.holes, [])
        self.assertAlmostEqual(area(result), 16.0)

    def test_intersection_inside_hole_is_none(self):
        self.assertIsNone(ops.intersection([make_square_with_hole(), make_square(1.5, 1.5, 2.5, 2.5)]))

    def test_intersection_across_hole_keeps_hole(self):
        result = ops.intersection([make_square_with_hole(), make_square(0, 0, 4, 4)])
        self.assertEqual(len(result.holes), 1)
        self.assertAlmostEqual(area(result), 12.0)

    def test_difference_of_hole_area_unchanged(self):
        result = ops.difference(make_square_with_hole(), [make_square(1.5, 1.5, 2.5, 2.5)])
        self.assertAlmostEqual(area(result), 12.0)

    def test_buffer_closes_small_hole(self):
        result = ops.buffer(make_square_with_hole(), 1)
        self.assertEqual(result.holes, [])

    def test_union_multipolygon_with_polygon(self):
        mp = MultiPolygon(polygons=[make_square(0, 0, 1, 1), make_square(5, 5, 6, 6)])
        result = ops.union([mp, make_square(1, 0, 5, 1)])
        self.assertIsInstance(result, MultiPolygon)
        self.assertAlmostEqual(area(result), 6.0)

    def test_union_bridges_multipolygon_parts(self):
        mp = MultiPolygon(polygons=[make_square(0, 0, 1, 1), make_square(2, 0, 3, 1)])
        result = ops.union([mp, make_square(1, 0, 2, 1)])
        self.assertIsInstance(result, Polygon)
        self.assertAlmostEqual(area(result), 3.0)

    def test_intersection_picks_one_part_of_multipolygon(self):
        mp = MultiPolygon(polygons=[make_square(0, 0, 1, 1), make_square(5, 5, 6, 6)])
        result = ops.intersection([mp, make_square(4, 4, 7, 7)])
        self.assertIsInstance(result, Polygon)
        self.assertEqual(result.bounding_box(), (5, 5, 6, 6))

    def test_difference_removes_multipolygon_part(self):
        mp = MultiPolygon(polygons=[make_square(0, 0, 1, 1), make_square(5, 5, 6, 6)])
        result = ops.difference(mp, [make_square(4, 4, 7, 7)])
        self.assertIsInstance(result, Polygon)
        self.assertEqual(result.bounding_box(), (0, 0, 1, 1))

    def test_invalid_bowtie_is_repaired(self):
        bowtie = Polygon(exterior=Ring.from_coords([[0, 0], [2, 2], [2, 0], [0, 2]]))
        result = ops.union([bowtie, make_square(10, 10, 11, 11)])
        self.assertAlmostEqual(area(result), 3.0)

    def test_overlapping_multipolygon_parts_keep_area(self):
        mp = MultiPolygon(polygons=[make_square(0, 0, 2, 2), make_square(1, 1, 3, 3)])
        self.assertAlmostEqual(area(ops.union([mp, make_square(10, 10, 11, 11)])), 8.0)
        self.assertAlmostEqual(area(ops.intersection([mp, make_square(0, 0, 3, 3)])), 7.0)

    def test_shapely_roundtrip(self):
        original = make_square_with_hole()
        restored = ops.from_shapely(ops.to_shapely(original))
        self.assertEqual(restored.bounding_box(), original.bounding_box())
        self.assertEqual(len(restored.holes), 1)
        self.assertAlmostEqual(area(restored), 12.0)

    def test_from_shapely_empty_is_none(self):
        from shapely.geometry import Polygon as ShpPolygon
        self.assertIsNone(ops.from_shapely(ShpPolygon()))

    def test_to_shapely_rejects_unknown_type(self):
        with self.assertRaises(TypeError):
            ops.to_shapely(Point(0, 0))


class _MockHandler:
    def __init__(
        self,
        method: str,
        path: str,
        body: dict | None = None,
        user_id: str = "test-user",
    ):
        self.command = method
        self.path = path
        self.status = None
        self._chunks: list[bytes] = []
        if body is not None:
            raw = json.dumps(body).encode()
            self.rfile = io.BytesIO(raw)
            self.headers = {
                "Content-Length": str(len(raw)),
                "X-User-Id": user_id,
            }
        else:
            self.rfile = io.BytesIO(b"")
            self.headers = {
                "Content-Length": "0",
                "X-User-Id": user_id,
            }

    def send_response(self, code: int) -> None:
        self.status = code

    def send_header(self, *_args) -> None:
        pass

    def end_headers(self) -> None:
        pass

    def log_date_time_string(self) -> str:
        return "test"

    def address_string(self) -> str:
        return "127.0.0.1"

    @property
    def wfile(self):
        return self

    def write(self, data: bytes) -> None:
        self._chunks.append(data)


class TestAPI(unittest.TestCase):

    def setUp(self):
        configure_test_repository(self)

    def _call(self, method: str, path: str, body: dict | None = None, user_id: str = "test-user") -> tuple[int, dict]:
        handler = _MockHandler(method, path, body, user_id=user_id)
        try:
            PolygonServiceHandler._dispatch(handler)
        except ValueError as e:
            api_server._json(handler, 400, {"error": str(e)})
        except Exception:
            api_server._json(handler, 500, {"error": "Внутренняя ошибка сервера"})
        payload = json.loads(b"".join(handler._chunks).decode()) if handler._chunks else {}
        return handler.status, payload

    def _create_polygon(self, name="test", x0=0, y0=0, x1=10, y1=10, user_id="test-user"):
        return self._call("POST", "/polygons", {
            "name": name,
            "geometry": {
                "type": "Polygon",
                "coordinates": [
                    [[x0,y0],[x1,y0],[x1,y1],[x0,y1],[x0,y0]]
                ]
            }
        }, user_id=user_id)

    def test_create_polygon(self):
        status, body = self._create_polygon("my polygon")
        self.assertEqual(status, 201)
        self.assertIn("id", body)
        self.assertEqual(body["name"], "my polygon")

    def test_list_polygons(self):
        self._create_polygon("p1")
        self._create_polygon("p2")
        status, body = self._call("GET", "/polygons")
        self.assertEqual(status, 200)
        self.assertEqual(body["count"], 2)

    def test_health(self):
        status, body = self._call("GET", "/health")
        self.assertEqual(status, 200)
        self.assertEqual(body["status"], "ok")

    def test_point_in_polygon_hit(self):
        self._create_polygon("zone")
        status, body = self._call("POST", "/query/point-in-polygon", {
            "point": [5, 5]
        })
        self.assertEqual(status, 200)
        self.assertEqual(body["matching_count"], 1)

    def test_point_in_polygon_miss(self):
        self._create_polygon("zone")
        status, body = self._call("POST", "/query/point-in-polygon", {
            "point": [50, 50]
        })
        self.assertEqual(status, 200)
        self.assertEqual(body["matching_count"], 0)

    def test_missing_geometry(self):
        status, body = self._call("POST", "/polygons", {"name": "no-geom"})
        self.assertEqual(status, 400)

    def test_missing_point(self):
        status, body = self._call("POST", "/query/point-in-polygon", {})
        self.assertEqual(status, 400)

    def test_create_polygon_from_wkt(self):
        status, body = self._call("POST", "/polygons", {
            "name": "wkt-poly",
            "wkt": "POLYGON ((0 0, 10 0, 10 10, 0 10, 0 0))",
        })
        self.assertEqual(status, 201)
        self.assertIn("wkt", body)
        self.assertIn("geometry", body)
        self.assertEqual(body["geometry"]["type"], "Polygon")

    def test_create_multipolygon(self):
        status, body = self._call("POST", "/polygons", {
            "name": "mp",
            "geometry": {
                "type": "MultiPolygon",
                "coordinates": [
                    [[[0,0],[1,0],[1,1],[0,1],[0,0]]],
                    [[[5,5],[6,5],[6,6],[5,6],[5,5]]],
                ],
            },
        })
        self.assertEqual(status, 201)
        self.assertEqual(body["geometry"]["type"], "MultiPolygon")

    def test_create_without_geometry_or_wkt(self):
        status, body = self._call("POST", "/polygons", {"name": "x"})
        self.assertEqual(status, 400)

    def test_get_polygon_by_id(self):
        _, created = self._create_polygon("one")
        status, body = self._call("GET", f"/polygons/{created['id']}")
        self.assertEqual(status, 200)
        self.assertEqual(body["name"], "one")

    def test_get_polygon_not_found(self):
        status, body = self._call("GET", "/polygons/no-such-id")
        self.assertEqual(status, 404)
        self.assertIn("error", body)

    def test_update_polygon_name(self):
        _, created = self._create_polygon("old")
        status, body = self._call("PUT", f"/polygons/{created['id']}", {"name": "new"})
        self.assertEqual(status, 200)
        self.assertEqual(body["name"], "new")

    def test_delete_polygon(self):
        _, created = self._create_polygon("gone")
        status, _ = self._call("DELETE", f"/polygons/{created['id']}")
        self.assertEqual(status, 200)
        status, _ = self._call("GET", f"/polygons/{created['id']}")
        self.assertEqual(status, 404)

    def test_stats(self):
        self._create_polygon("a")
        status, body = self._call("GET", "/stats")
        self.assertEqual(status, 200)
        self.assertEqual(body["polygon_count"], 1)
        expected = "PostGIS GiST" if storage_mode() == "postgres" else "GridIndex"
        self.assertEqual(body["index"]["type"], expected)

    def test_list_trailing_slash(self):
        self._create_polygon("a")
        status, body = self._call("GET", "/polygons/")
        self.assertEqual(status, 200)
        self.assertEqual(body["count"], 1)

    def test_options(self):
        status, body = self._call("OPTIONS", "/polygons")
        self.assertEqual(status, 204)
        self.assertEqual(body, {})

    def test_missing_user_id(self):
        status, body = self._call("GET", "/polygons", user_id="")
        self.assertEqual(status, 400)
        self.assertIn("X-User-Id", body["error"])

    def test_user_isolation(self):
        self._create_polygon("dev polygon", user_id="developer")
        status, body = self._call("GET", "/polygons", user_id="other-user")
        self.assertEqual(status, 200)
        self.assertEqual(body["count"], 0)

    def test_cannot_get_other_users_polygon(self):
        _, created = self._create_polygon("secret", user_id="developer")
        status, body = self._call("GET", f"/polygons/{created['id']}", user_id="other-user")
        self.assertEqual(status, 404)
        self.assertIn("error", body)

    def _ids(self, *squares, user_id="test-user"):
        return [self._create_polygon(f"p{i}", *sq, user_id=user_id)[1]["id"] for i, sq in enumerate(squares)]

    def _operation(self, name, body, user_id="test-user"):
        return self._call("POST", f"/operations/{name}", body, user_id=user_id)

    def test_operation_union(self):
        ids = self._ids((0, 0, 2, 2), (1, 1, 3, 3))
        status, body = self._operation("union", {"polygon_ids": ids})
        self.assertEqual(status, 200)
        self.assertEqual(body["operation"], "union")
        self.assertEqual(body["polygon_ids"], ids)
        self.assertEqual(body["geometry"]["type"], "Polygon")
        self.assertTrue(body["wkt"].startswith("POLYGON"))
        self.assertAlmostEqual(area(geometry_from_geojson(body["geometry"])), 7.0)

    def test_operation_union_disjoint_is_multipolygon(self):
        ids = self._ids((0, 0, 1, 1), (5, 5, 6, 6))
        status, body = self._operation("union", {"polygon_ids": ids})
        self.assertEqual(status, 200)
        self.assertEqual(body["geometry"]["type"], "MultiPolygon")
        self.assertTrue(body["wkt"].startswith("MULTIPOLYGON"))

    def test_operation_intersection(self):
        ids = self._ids((0, 0, 2, 2), (1, 1, 3, 3))
        status, body = self._operation("intersection", {"polygon_ids": ids})
        self.assertEqual(status, 200)
        self.assertAlmostEqual(area(geometry_from_geojson(body["geometry"])), 1.0)

    def test_operation_intersection_empty_result(self):
        ids = self._ids((0, 0, 1, 1), (5, 5, 6, 6))
        status, body = self._operation("intersection", {"polygon_ids": ids})
        self.assertEqual(status, 200)
        self.assertIsNone(body["geometry"])
        self.assertIsNone(body["wkt"])

    def test_operation_difference_uses_first_as_base(self):
        ids = self._ids((0, 0, 4, 4), (1, 1, 3, 3))
        status, body = self._operation("difference", {"polygon_ids": ids})
        self.assertEqual(status, 200)
        result = geometry_from_geojson(body["geometry"])
        self.assertEqual(len(result.holes), 1)
        self.assertAlmostEqual(area(result), 12.0)
        _, reverse = self._operation("difference", {"polygon_ids": ids[::-1]})
        self.assertIsNone(reverse["geometry"])

    def test_operation_difference_needs_two(self):
        ids = self._ids((0, 0, 1, 1))
        status, body = self._operation("difference", {"polygon_ids": ids})
        self.assertEqual(status, 400)
        self.assertIn("минимум 2", body["error"])

    def test_operation_buffer(self):
        ids = self._ids((0, 0, 2, 2))
        status, body = self._operation("buffer", {"polygon_ids": ids, "distance": 1})
        self.assertEqual(status, 200)
        result = geometry_from_geojson(body["geometry"])
        self.assertEqual(result.bounding_box(), (-1, -1, 3, 3))

    def test_operation_buffer_negative_collapse(self):
        ids = self._ids((0, 0, 1, 1))
        status, body = self._operation("buffer", {"polygon_ids": ids, "distance": -5})
        self.assertEqual(status, 200)
        self.assertIsNone(body["geometry"])

    def test_operation_buffer_requires_one_polygon(self):
        ids = self._ids((0, 0, 1, 1), (2, 2, 3, 3))
        status, _ = self._operation("buffer", {"polygon_ids": ids, "distance": 1})
        self.assertEqual(status, 400)

    def test_operation_buffer_bad_distance(self):
        ids = self._ids((0, 0, 1, 1))
        for bad in (None, "1", True):
            with self.subTest(distance=bad):
                body = {"polygon_ids": ids}
                if bad is not None:
                    body["distance"] = bad
                status, _ = self._operation("buffer", body)
                self.assertEqual(status, 400)

    def test_operation_union_needs_two(self):
        ids = self._ids((0, 0, 1, 1))
        status, _ = self._operation("union", {"polygon_ids": ids})
        self.assertEqual(status, 400)

    def test_operation_bad_polygon_ids(self):
        for bad in ({}, {"polygon_ids": []}, {"polygon_ids": "abc"}, {"polygon_ids": [1, 2]}):
            with self.subTest(body=bad):
                status, body = self._operation("union", bad)
                self.assertEqual(status, 400)
                self.assertIn("polygon_ids", body["error"])

    def test_operation_unknown_polygon(self):
        ids = self._ids((0, 0, 1, 1))
        status, body = self._operation("union", {"polygon_ids": ids + ["no-such-id"]})
        self.assertEqual(status, 404)
        self.assertIn("no-such-id", body["error"])

    def test_operation_other_users_polygon(self):
        mine = self._ids((0, 0, 2, 2))
        foreign = self._ids((1, 1, 3, 3), user_id="developer")
        status, _ = self._operation("intersection", {"polygon_ids": mine + foreign})
        self.assertEqual(status, 404)

    def test_operation_unknown_name(self):
        ids = self._ids((0, 0, 1, 1), (1, 1, 2, 2))
        status, _ = self._operation("xor", {"polygon_ids": ids})
        self.assertEqual(status, 404)

    def test_operation_get_not_allowed(self):
        status, _ = self._call("GET", "/operations/union")
        self.assertEqual(status, 404)

    def test_operation_requires_user_id(self):
        status, body = self._operation("union", {"polygon_ids": ["a", "b"]}, user_id="")
        self.assertEqual(status, 400)
        self.assertIn("X-User-Id", body["error"])

    def test_operation_does_not_change_stored_polygons(self):
        ids = self._ids((0, 0, 2, 2), (1, 1, 3, 3))
        self._operation("union", {"polygon_ids": ids})
        status, body = self._call("GET", "/polygons")
        self.assertEqual(body["count"], 2)
        _, first = self._call("GET", f"/polygons/{ids[0]}")
        self.assertAlmostEqual(area(geometry_from_geojson(first["geometry"])), 4.0)


if __name__ == "__main__":
    unittest.main(verbosity=2)