"""All mapped tables for Alembic, registered on the shared declarative base."""

from cg_backend.auth import orm as auth_models  # noqa: F401
from cg_backend.database.base import Base
from cg_backend.matches import models as match_models  # noqa: F401
from cg_backend.players import models as player_models  # noqa: F401
from cg_backend.playtests import models as playtest_models  # noqa: F401
from cg_backend.social.friends import models as friend_models  # noqa: F401
from cg_backend.social.invitations import models as invitation_models  # noqa: F401
from cg_backend.social.presence import models as presence_models  # noqa: F401
from cg_backend.statistics import models as statistics_models  # noqa: F401

metadata = Base.metadata
