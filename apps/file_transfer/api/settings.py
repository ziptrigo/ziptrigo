"""`GET /api/ft/settings`: what the site offers, for a client to know before it uploads anything."""

from apps.accounts.auth import JWTAuth

from ..models import FileTransferSettings
from ..schemas import FileTransferSettingsSchema
from .router import router


@router.get('/settings', response=FileTransferSettingsSchema, auth=JWTAuth())
def get_settings(request):
    """What this site offers for sending files: whether photo albums are available."""
    return {'albums_available': FileTransferSettings.load().albums_enabled}
