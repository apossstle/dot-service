from geometry.types import MultiPolygon, Point
from geometry.wkt import parse_wkt
from storage.repository import InMemoryRepository

from test_all import make_square, make_square_with_hole


class TestPostgresRepository:

    def test_create_and_get(self, postgres_repository):
        repo, _ = postgres_repository
        polygon = make_square(0.123456789012345, 0, 10, 10)
        record = repo.create("Зона №1", polygon, "alice", {"active": True, "tags": ["зона"]})

        fetched = repo.get(record.id, owner_id="alice")
        assert fetched.to_dict() == record.to_dict()
        assert fetched.geometry.to_geojson() == polygon.to_geojson()
        assert fetched.created_at == fetched.updated_at

    def test_persistence_between_instances(self, postgres_repository):
        from storage.postgres import PostgresRepository

        repo, test_url = postgres_repository
        record = repo.create("saved", make_square(0, 0, 10, 10), "alice")
        reopened = PostgresRepository(test_url)
        assert reopened.get(record.id).to_dict() == record.to_dict()

    def test_missing_id(self, postgres_repository):
        repo, _ = postgres_repository
        assert repo.get("missing") is None
        assert repo.update("missing", name="name") is None
        assert not repo.delete("missing")

    def test_list_and_count_by_owner(self, postgres_repository):
        repo, _ = postgres_repository
        first = repo.create("first", make_square(0, 0, 10, 10), "alice")
        second = repo.create("second", make_square(0, 0, 10, 10), "bob")
        assert repo.list_by_owner("alice") == [first]
        assert repo.list_all() == [first, second]
        assert repo.count_by_owner("alice") == 1
        assert repo.count() == 2

    def test_owner_scoped_read_and_mutations(self, postgres_repository):
        repo, _ = postgres_repository
        record = repo.create("private", make_square(0, 0, 10, 10), "alice")
        assert repo.get(record.id, owner_id="bob") is None
        assert repo.update(record.id, name="changed", owner_id="bob") is None
        assert not repo.delete(record.id, owner_id="bob")
        assert repo.get(record.id, owner_id="alice").name == "private"

    def test_update_geometry_and_clear_properties(self, postgres_repository):
        repo, _ = postgres_repository
        record = repo.create("old", make_square(0, 0, 10, 10), "alice", {"old": True})

        changed = repo.update(
            record.id, name="new", geometry=make_square(20, 20, 30, 30),
            properties={}, owner_id="alice",
        )

        assert changed.name == "new"
        assert changed.properties == {}
        assert changed.created_at == record.created_at
        assert changed.updated_at >= record.updated_at
        assert not repo.find_containing_point(Point(5, 5), "alice")
        assert repo.find_containing_point(Point(25, 25), "alice") == [changed]

    def test_update_preserves_unspecified_fields(self, postgres_repository):
        repo, _ = postgres_repository
        record = repo.create("old", make_square(0, 0, 10, 10), "alice", {"value": 1})
        changed = repo.update(record.id, name="new")
        assert changed.geometry == record.geometry
        assert changed.properties == record.properties
        assert changed.owner_id == record.owner_id

    def test_delete_removes_index_match(self, postgres_repository):
        repo, _ = postgres_repository
        record = repo.create("removed", make_square(0, 0, 10, 10), "alice")
        assert repo.delete(record.id, owner_id="alice")
        assert repo.get(record.id) is None
        assert not repo.find_containing_point(Point(5, 5), "alice")

    def test_matches_are_scoped_and_ordered(self, postgres_repository):
        repo, _ = postgres_repository
        memory = InMemoryRepository()
        for backend in (repo, memory):
            backend.create("first", make_square(0, 0, 10, 10), "alice")
            backend.create("other owner", make_square(0, 0, 10, 10), "bob")
            backend.create("second", make_square(3, 3, 7, 7), "alice")
            assert [record.name for record in backend.find_containing_point(Point(5, 5), "alice")] == [
                "first", "second",
            ]
            assert not backend.find_containing_point(Point(50, 50), "alice")

    def test_outer_edges_and_vertices(self, postgres_repository):
        repo, _ = postgres_repository
        record = repo.create("boundary", make_square(0, 0, 10, 10), "alice")
        for point in (Point(5, 0), Point(0, 0)):
            assert repo.find_containing_point(point, "alice", include_boundary=True) == [record]
            assert not repo.find_containing_point(point, "alice", include_boundary=False)

    def test_hole_and_inner_boundary(self, postgres_repository):
        repo, _ = postgres_repository
        record = repo.create("hole", make_square_with_hole(), "alice")
        assert repo.find_containing_point(Point(0.5, 0.5), "alice") == [record]
        assert not repo.find_containing_point(Point(2, 2), "alice")
        assert repo.find_containing_point(Point(2, 1), "alice") == [record]
        assert not repo.find_containing_point(Point(2, 1), "alice", include_boundary=False)

    def test_multipolygon_roundtrip_and_search(self, postgres_repository):
        repo, _ = postgres_repository
        parts = [make_square(0, 0, 1, 1), make_square(5, 5, 6, 6)]
        for polygons in (parts[:1], parts):
            geometry = MultiPolygon(polygons)
            record = repo.create("multi", geometry, str(len(polygons)))
            assert record.geometry.to_geojson() == geometry.to_geojson()
            assert repo.find_containing_point(Point(0.5, 0.5), record.owner_id) == [record]
            assert not repo.find_containing_point(Point(3, 3), record.owner_id)
        assert repo.find_containing_point(Point(5.5, 5.5), record.owner_id) == [record]

    def test_invalid_geometry_matches_memory(self, postgres_repository):
        repo, _ = postgres_repository
        memory = InMemoryRepository()
        geometry = parse_wkt("POLYGON ((0 0, 4 4, 4 0, 0 4, 0 0))")
        for backend in (repo, memory):
            backend.create("bow-tie", geometry, "alice")
        for algorithm in ("ray_casting", "winding_number"):
            for point in (Point(1, 2), Point(2, 2), Point(2, 3)):
                for include_boundary in (True, False):
                    args = point, "alice", algorithm, include_boundary
                    assert [record.name for record in repo.find_containing_point(*args)] == [
                        record.name for record in memory.find_containing_point(*args)
                    ]

    def test_index_stats(self, postgres_repository):
        repo, _ = postgres_repository
        repo.create("zone", make_square(0, 0, 10, 10), "alice")
        assert repo.index_stats() == {"type": "PostGIS GiST", "polygon_count": 1}
