"""Read the collections needed by the Sessions listing without decoding billing or event history."""
import msgspec


class DashboardSource(msgspec.Struct):
    sessions: list
    partners: list = []
    users: list = []
    notifications_admin: list = []
    session_catalogue_conflicts: list = []
    cnaps_tracking_manual_nubs: dict = {}
    cnaps_tracking_deleted_keys: list = []
    cnaps_status_change_notifications: dict = {}


_decoder = msgspec.json.Decoder(DashboardSource)


def read(path):
    # Writers replace the file atomically. An open descriptor sees one version.
    try:
        with open(path, "rb") as source:
            return msgspec.structs.asdict(_decoder.decode(source.read()))
    except (OSError, msgspec.DecodeError):
        return None
