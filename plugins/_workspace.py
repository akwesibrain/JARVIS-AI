"""Run a short, bounded number of workspace lookups away from the HUD thread."""
from threading import BoundedSemaphore, Thread

_slots = BoundedSemaphore(2)


def run_workspace(player, title, working, operation, *, area="workspace"):
    """Deliver private result text to the desktop panel when it is available."""
    if not _slots.acquire(blocking=False):
        return f"The {area} is busy. Try again in a moment."

    def perform():
        try:
            message, content = operation()
            if callable(getattr(player, "show_content", None)):
                player.show_content(title, content or message)
            return message
        except ValueError as error:
            message = str(error)
        except RuntimeError as error:
            message = str(error)
        except Exception:
            message = f"The {area} operation failed. See the desktop settings."
        finally:
            _slots.release()

        if callable(getattr(player, "write_log", None)):
            try:
                player.write_log(f"SYS: {message}")
            except Exception:
                pass
        return message

    if not callable(getattr(player, "show_content", None)):
        return perform()
    try:
        Thread(target=perform, name="jarvis-workspace-plugin", daemon=True).start()
    except RuntimeError:
        _slots.release()
        return f"The {area} operation could not start."
    return working
