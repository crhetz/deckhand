"""Runs a command on a pseudo-terminal and types answers at its [y/N] / [1-n] prompts (POSIX only)."""
import os
import re
import subprocess
import time


def run_pty(cmd, env, answer, cwd=None):
    """Runs cmd with a pseudo-terminal on stdin and stderr (stdout piped), types answer."""
    import pty
    import select
    mfd, sfd = pty.openpty()
    out_r, out_w = os.pipe()
    p = subprocess.Popen(cmd, env=env, stdin=sfd, stdout=out_w, stderr=sfd, close_fds=True, cwd=cwd)
    os.close(sfd)
    os.close(out_w)
    err, out, sent = b"", b"", 0
    answers = answer.split("|") if answer else [""]
    fds = [mfd, out_r]
    deadline = time.time() + 60
    while fds and time.time() < deadline:
        r, _, _ = select.select(fds, [], [], 0.2)
        for fd in r:
            try:
                chunk = os.read(fd, 4096)
            except OSError:  # EIO: the terminal closed when the program ended
                chunk = b""
            if not chunk:
                fds.remove(fd)
            elif fd == mfd:
                err += chunk
            else:
                out += chunk
        prompts = len(re.findall(rb"(?:^|[\r\n])(?:\x1b\[[0-9;]*m)*\?(?:\x1b\[[0-9;]*m)* ", err))  # every prompt starts a line with "? "
        if sent < min(prompts, len(answers)):
            os.write(mfd, (answers[sent] + "\n").encode())
            sent += 1
    p.wait(timeout=5)
    os.close(mfd)
    os.close(out_r)
    e = err.decode("utf-8", "replace")
    for a in answers[:sent]:  # typed answers echo back on the terminal
        e = e.replace(a + "\r\n", "", 1)
    return out.decode("utf-8", "replace"), e, p.returncode
