"""Naming a concept, and un-naming it.

A taxonomy entry is a *pointer*: "this identifier means this concept, from here until it is
retired". Adding and retiring pointers is how every naming change is made — renaming a concept
is add-then-retire, giving it a second spelling is add-and-leave-both, and a code that turns
out to cover two substances becomes a group by pointing at both. Nothing is ever deleted: an
identifier that once resolved keeps resolving, which is the whole reason the rows carry a
window instead of being edited in place.

The one exception is a concept that has never been published: nothing can have read it, so
there is no reference to keep alive, and a typo in a fresh name is fixed in place
(`PATCH …/pointers/{id}`) instead of leaving a retired misspelling behind forever.

Addressed by concept id throughout — the operations are about *which* concept a name points at,
so naming the concept by one of its names would be circular the moment it has more than one.
"""
from datetime import datetime

from fastapi import APIRouter, Depends, HTTPException
from sqlalchemy import select
from sqlalchemy.orm import Session

from .. import services
from ..config import settings
from ..db import get_db
from ..deps import require_capability
from ..models import ORIGIN_USER, ConceptTaxonomy, Config, Taxonomy, User, _utcnow
from ..schemas import PointerCreate, PointerOut, PointerRename
from ..security import CAN_EDIT
from .concepts import concept_or_404

router = APIRouter(tags=["pointers"])

_editor = require_capability(CAN_EDIT)


def _refuse_taken_name(
    db: Session,
    tax: Taxonomy,
    taxonomy_key: str,
    identifier: str,
    concept_id: int,
    confirm_group: bool,
    now: datetime,
) -> None:
    """409 unless `identifier` may become a name of `concept_id` in `tax`.

    Two 409s, deliberately different: the identifier already pointing at *this* concept is a
    mistake with no meaning to confirm, while it pointing at *another* concept is a group —
    legitimate, but never accidental, so it takes `confirm_group`.
    """
    active = list(
        db.scalars(
            select(ConceptTaxonomy).where(
                ConceptTaxonomy.taxonomy_id == tax.id,
                ConceptTaxonomy.identifier == identifier,
                services.pointer_active_at(now),
            )
        )
    )
    if any(ct.concept_id == concept_id for ct in active):
        raise HTTPException(
            409, f"Concept #{concept_id} is already named '{identifier}' in '{taxonomy_key}'."
        )
    services.refuse_auto_generated_name(
        db, taxonomy_key, identifier, {ct.concept_id for ct in active}
    )
    if active and not confirm_group:
        raise HTTPException(
            409,
            {
                "error": "name_exists",
                "taxonomy": taxonomy_key,
                "name": identifier,
                "members": [
                    {"id": ct.concept_id, "name": ct.identifier, "display_name": ct.display_name}
                    for ct in active
                ],
            },
        )


@router.post(
    "/concept/id/{concept_id}/pointers",
    response_model=PointerOut,
    status_code=201,
    summary="Point an identifier at a concept",
)
def add_pointer(
    concept_id: int,
    body: PointerCreate,
    db: Session = Depends(get_db),
    _user: User = Depends(_editor),
):
    """Register `identifier` for this concept in `taxonomy`.

    Refused with 409 when the name is taken (see `_refuse_taken_name`). Re-adding an identifier this
    concept once held and retired mints a new row rather than reviving the old one, so the
    history says the name was gone in between.
    """
    concept = concept_or_404(db, concept_id)
    taxonomy_key = body.taxonomy or settings.default_taxonomy
    tax = db.scalar(select(Taxonomy).where(Taxonomy.key == taxonomy_key))
    if tax is None:
        raise HTTPException(404, f"Taxonomy '{taxonomy_key}' not found")

    now = _utcnow()
    _refuse_taken_name(
        db, tax, taxonomy_key, body.identifier, concept.id, body.confirm_group, now
    )

    ct = ConceptTaxonomy(
        concept_id=concept.id,
        taxonomy_id=tax.id,
        identifier=body.identifier,
        display_name=body.display_name,
        relationship=body.relationship,
        origin=ORIGIN_USER,
        created_at=now,
    )
    db.add(ct)
    db.commit()
    db.refresh(ct)
    return {"taxonomy": taxonomy_key, "concept_id": concept.id, **services.pointer_info(ct)}


@router.post(
    "/concept/id/{concept_id}/pointers/{pointer_id}/deprecate",
    response_model=PointerOut,
    summary="Retire one of a concept's names",
)
def deprecate_pointer(
    concept_id: int,
    pointer_id: int,
    db: Session = Depends(get_db),
    user: User = Depends(_editor),
):
    """Close a pointer's window. The identifier keeps resolving — reads fall back to retired
    pointers when nothing active matches — but it no longer lists, and the app badges it.

    Orphan guard: a live concept must keep at least one active name, or nothing could reach it
    but its id. Retiring the last one is only allowed once the concept itself is deprecated.
    """
    concept = concept_or_404(db, concept_id)
    ct = db.get(ConceptTaxonomy, pointer_id)
    if ct is None or ct.concept_id != concept.id:
        raise HTTPException(404, f"Concept #{concept.id} has no pointer #{pointer_id}")
    now = _utcnow()
    if ct.deprecated_at is not None:
        raise HTTPException(409, f"Pointer #{pointer_id} is already retired")

    remaining = db.scalar(
        select(ConceptTaxonomy.id).where(
            ConceptTaxonomy.concept_id == concept.id,
            ConceptTaxonomy.id != ct.id,
            services.pointer_active_at(now),
        )
    )
    if remaining is None and concept.deprecated_at is None:
        raise HTTPException(
            409,
            f"'{ct.identifier}' is the last name of concept #{concept.id}; add another name "
            f"first, or deprecate the concept.",
        )

    ct.deprecated_at = now
    ct.deprecated_by = user.id
    db.commit()
    db.refresh(ct)
    tax_key = db.get(Taxonomy, ct.taxonomy_id).key
    return {"taxonomy": tax_key, "concept_id": concept.id, **services.pointer_info(ct)}


@router.patch(
    "/concept/id/{concept_id}/pointers/{pointer_id}",
    response_model=PointerOut,
    summary="Change a name's display name, or rename an unpublished concept in place",
)
def rename_pointer_in_place(
    concept_id: int,
    pointer_id: int,
    body: PointerRename,
    db: Session = Depends(get_db),
    _user: User = Depends(_editor),
):
    """Rewrite a name's identifier and/or display name, without keeping the old spelling.

    The **display name** is a label: nothing references it and no import writes it after a
    name is created, so it can be changed on any active name, published or imported.

    The **identifier** only while the concept has no published version from any source — a
    concept that is unconfigured or has drafts only. Until then no client can have loaded it,
    so the old name has nothing to keep resolving for. Refused (409) otherwise, and for an
    imported name (`origin=import`): the importer matches concepts by name, so rewriting one
    would make the next import mint a duplicate concept under the old name. Both cases rename
    the usual way, by adding the new name and retiring the old one.

    A deprecated concept is refused outright (409): it is retired, and its names are what old
    links and code still resolve through.
    """
    concept = concept_or_404(db, concept_id)
    if concept.deprecated_at is not None:
        raise HTTPException(
            409,
            {
                "error": "concept_deprecated",
                "message": f"Concept #{concept.id} is deprecated; its names can no longer be "
                "edited.",
            },
        )
    ct = db.get(ConceptTaxonomy, pointer_id)
    if ct is None or ct.concept_id != concept.id:
        raise HTTPException(404, f"Concept #{concept.id} has no pointer #{pointer_id}")
    if ct.deprecated_at is not None:
        raise HTTPException(409, f"Pointer #{pointer_id} is retired; it cannot be renamed")

    fields = body.model_fields_set - {"confirm_group"}
    if not fields:
        raise HTTPException(400, "Nothing to rename: give an identifier or a display_name")
    if "identifier" in fields and body.identifier is None:
        raise HTTPException(400, "identifier cannot be null")

    tax = db.get(Taxonomy, ct.taxonomy_id)
    if "identifier" in fields and body.identifier != ct.identifier:
        if ct.origin != ORIGIN_USER:
            raise HTTPException(
                409,
                {
                    "error": "imported_name",
                    "message": f"'{ct.identifier}' comes from the reference import and cannot "
                    "be rewritten in place; add a new name and retire this one instead.",
                },
            )
        published = db.scalar(
            select(Config.id)
            .where(Config.concept_id == concept.id, Config.status == "published")
            .limit(1)
        )
        if published is not None:
            raise HTTPException(
                409,
                {
                    "error": "concept_published",
                    "message": f"Concept #{concept.id} has a published version, so its names "
                    "may be in use; add a new name and retire this one instead.",
                },
            )
        _refuse_taken_name(
            db, tax, tax.key, body.identifier, concept.id, body.confirm_group, _utcnow()
        )
        ct.identifier = body.identifier
    if "display_name" in fields:
        ct.display_name = body.display_name
    db.commit()
    db.refresh(ct)
    return {"taxonomy": tax.key, "concept_id": concept.id, **services.pointer_info(ct)}
