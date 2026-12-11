from kernel_domain.enumeration import Enumeration


class UserEventType(Enumeration):
    REGISTERED = (1, "user.registered.v1")
    PASSWORD_CHANGED = (2, "user.password_changed.v1")
    DEACTIVATION_REQUESTED = (3, "user.deactivation_requested.v1")
    DEACTIVATED = (4, "user.deactivated.v1")
    ACTIVATED = (5, "user.activated.v1")
    DELETED = (6, "user.deleted.v1")
    ROLE_CHANGED = (7, "user.role_changed.v1")
