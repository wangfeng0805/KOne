"""Compatibility adapter for knowledge originally uploaded from a QA library."""
from ..models import Library, TestCase
from ..services.enterprise import Source
from .records import Space, RequirementLink, link_case


def bind(db, library_id):
    space = db.query(Space).filter_by(legacy_library=library_id).first()
    if not space:
        space = Space(legacy_library=library_id, name=db.get(Library, library_id).name)
        db.add(space)
        db.flush()
    return space


def bootstrap(db):
    for library_id, in db.query(Library.id).all():
        space = bind(db, library_id)
        db.query(Source).filter_by(library_id=library_id, space_id="").update({"space_id":space.id})
    missing = ~db.query(RequirementLink).filter(
        RequirementLink.case_id == TestCase.id,
        RequirementLink.revision == TestCase.revision).exists()
    for case in db.query(TestCase).filter(TestCase.requirement_ids != "", missing).yield_per(500):
        link_case(db, case)
    db.commit()
