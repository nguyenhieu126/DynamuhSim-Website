"""Saved map positions, shared by everybody who uses this server."""
from fastapi import APIRouter, Depends, HTTPException, Request, Response

from app.api.auth import CurrentUser, check_origin, require_user
from app.core.permissions import Permission, permits
from app.services.places import DuplicateName, Place, PlaceInput, PlaceName

router = APIRouter(prefix="/api/places", tags=["places"])


def require_editor(request: Request, user: CurrentUser = Depends(require_user)) -> CurrentUser:
    check_origin(request)
    if not permits(user.role, Permission.OPERATE_ROBOT):
        raise HTTPException(403, "This account cannot change saved places.")
    return user


def run(operation, *args):
    try:
        return operation(*args)
    except DuplicateName:
        raise HTTPException(409, "A place with this name already exists on this map.") from None
    except KeyError:
        raise HTTPException(404, "Place not found.") from None
    except OverflowError:
        raise HTTPException(409, "Too many saved places.") from None
    except (OSError, ValueError, TypeError):
        raise HTTPException(503, "Saved places are unavailable.") from None


@router.get("", response_model=list[Place], dependencies=[Depends(require_user)])
def list_places(request: Request):
    return run(request.app.state.places.list)


@router.post("", response_model=Place, status_code=201)
def add_place(data: PlaceInput, request: Request, user: CurrentUser = Depends(require_editor)):
    return run(request.app.state.places.add, data, user.full_name)


@router.put("/{place_id}", response_model=Place, dependencies=[Depends(require_editor)])
def rename_place(place_id: str, data: PlaceName, request: Request):
    return run(request.app.state.places.rename, place_id, data.name)


@router.delete("/{place_id}", status_code=204, dependencies=[Depends(require_editor)])
def delete_place(place_id: str, request: Request):
    run(request.app.state.places.delete, place_id)
    return Response(status_code=204)
