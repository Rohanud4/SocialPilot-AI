"""Safe operator checks. Only fetch provider data and refresh authorization where needed."""
from app.core.config import DEMO,env
from app.integrations import social,sync
from app.models import Account,Session


def verify(db,a):
    sync.profile(a)
    observed=list(sync.media(a))
    if a.platform=="YouTube":
        comments=list(sync.youtube(a))
    elif observed:
        comments=list(sync.comments(a,observed[0][0]))
    else:
        comments=None
    missing=sync.permissions(a)["missing"]
    print(f"  Profile verified. Posts returned: {len(observed)}.")
    print(f"  Comments returned: {len(comments)}." if comments is not None else "  No post available for a comment check.")
    print("  Missing grants: "+(", ".join(missing) or "none reported"))


def main():
    print("Mode: "+("demo" if DEMO else "live, provider read checks only"))
    with Session.begin() as db:
        for platform in ("Instagram","Facebook","YouTube"):
            print(platform)
            prefix="GOOGLE_CLIENT" if platform=="YouTube" else "META_APP"
            absent=[prefix+k for k in ("_ID","_SECRET") if not env(prefix+k)]
            rows=db.query(Account).filter_by(platform=platform,demo=False).filter(Account.status!="Disconnected").all()
            if absent:print("  Missing: "+", ".join(absent))
            if not rows or DEMO or absent:
                print("  No authorized read test. Permissions unknown.")
                continue
            for a in rows:
                try:verify(db,a)
                except (social.ProviderError,social.Wait,social.Unknown) as exc:print("  Check failed: "+str(exc))
                except (KeyError,ValueError):print("  Incomplete response. Check account roles and permissions.")
if __name__=="__main__":main()
