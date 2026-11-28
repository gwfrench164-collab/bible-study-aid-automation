"""Install the launchd runner copy atomically, preserving prior versions."""
from pathlib import Path
import argparse,hashlib,os,tempfile


def install_runner(source,destination):
    source,destination=Path(source),Path(destination)
    content=source.read_bytes()
    compile(content,str(source),'exec')
    if destination.exists():
        previous=destination.read_bytes()
        if previous==content:return False
        archive=destination.parent/'runner-history'
        archive.mkdir(parents=True,exist_ok=True)
        old=archive/(hashlib.sha256(previous).hexdigest()+'.py')
        if not old.exists():old.write_bytes(previous)
    destination.parent.mkdir(parents=True,exist_ok=True)
    fd,temp=tempfile.mkstemp(prefix='.runner-',dir=destination.parent)
    try:
        with os.fdopen(fd,'wb') as stream:
            stream.write(content);stream.flush();os.fsync(stream.fileno())
        os.replace(temp,destination)
    finally:
        if os.path.exists(temp):os.unlink(temp)
    return True

if __name__=='__main__':
    import fcntl
    parser=argparse.ArgumentParser(description=__doc__)
    parser.parse_args()
    source=Path(__file__).with_name('scheduled_intake.py')
    target=Path.home()/'Library/Application Support/BibleStudyAid/intake/scheduled_intake.py'
    lock=Path.home()/'Library/Caches/BibleStudyAid/update.flock';lock.parent.mkdir(parents=True,exist_ok=True)
    with lock.open('a+') as handle:
        fcntl.flock(handle,fcntl.LOCK_EX|fcntl.LOCK_NB)
        changed=install_runner(source,target)
    print('Scheduled runner installed.' if changed else 'Scheduled runner already matches the repository.')
