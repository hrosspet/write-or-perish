"""Work that holds rows of accounts for as short as it can.

``locked`` runs a piece of work that locks rows. Whatever takes its time,
the data keys of the texts it reads and writes, is there before it begins.

The order is the same everywhere, so that two of them never wait for each
other: a person of the archive (PublicPerson), then the accounts, all with
one ``lock_accounts`` in the order of their ids, then introductions and
what belongs to them.
"""
from backend.extensions import db


def lock_accounts(user_ids):
    """Lock the accounts until the commit, and read them again, so that a
    change of their settings is either seen from here on or comes after
    what is saved. Always in the order of their ids: two people may be
    saving something about each other. (With key_share: a row that is
    saved for an account checks that the account exists, which a full lock
    would make wait.)"""
    from backend.models import User
    User.query.filter(User.id.in_(set(user_ids))).order_by(
        User.id).populate_existing().with_for_update(key_share=True).all()


def locked(work, new_texts=0):
    """work() in a transaction of its own, committed here; returns what
    work() returns. While it holds its locks no data key is asked for: one
    that is missing ends the transaction, is fetched, and work() starts
    again. So work() only reads and writes the database, and leaves what
    it was given as it is. *new_texts*: how many texts it will encrypt."""
    from backend.utils.encryption import KeyNeeded, KeysAtHand
    keys = KeysAtHand(new=new_texts)
    keys.fetch()
    while True:
        # Also makes what work() reads fresh.
        db.session.commit()
        try:
            with keys:
                out = work()
                db.session.flush()
            db.session.commit()
            return out
        except KeyNeeded as e:
            needed = e
            db.session.rollback()
        except Exception:
            db.session.rollback()
            raise
        keys.fetch(needed)
