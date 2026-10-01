"""The bridge to the CV pipeline checkout (D:\\Gamescope\\CV on the laptop, /cv in the container).

The console never re-implements what the fleet already does: key layouts, unit ids, plan arithmetic, the rig
bundle, the board's delivery logic all come from the pipeline modules. Their AWS clients are rebuilt here from the
signed-in operator's session (the pipeline's own S3Store / SqsQueue use boto3's default credentials).
"""
from __future__ import annotations

import importlib
import sys
from functools import lru_cache

import boto3

from . import config


class CvMissing(RuntimeError):
    pass


@lru_cache(maxsize=1)
def _path() -> str:
    p = config.cv_repo()
    if p is None:
        raise CvMissing("the CV pipeline checkout was not found -- set CONSOLE_CV_REPO (or mount it at /cv)")
    s = str(p)
    if s not in sys.path:
        sys.path.insert(0, s)
    return s


def mod(name: str):
    """import pipeline.<name> (or a top-level module of the repo) from the CV checkout."""
    _path()
    return importlib.import_module(name if "." in name or name in ("preflight", "match_status") else f"pipeline.{name}")


def available() -> bool:
    try:
        _path()
        return True
    except CvMissing:
        return False


def store_url(env) -> str:
    return f"s3://{env.bucket}/{env.store_prefix}".rstrip("/")


def hub_store(env, sess: boto3.Session):
    """The fleet's hub (s3://<bucket>/matches) through the operator's credentials."""
    ms = mod("match_store")
    st = ms.S3Store.__new__(ms.S3Store)
    st.bucket = env.bucket
    st.prefix = (env.store_prefix or "").strip("/")
    st.s3 = sess.client("s3", region_name=env.region)
    return st


def hub_queue(url: str, env, sess: boto3.Session):
    ms = mod("match_store")
    q = ms.SqsQueue.__new__(ms.SqsQueue)
    q.url = url
    q.sqs = sess.client("sqs", region_name=env.region)
    return q


def local_store(root: str):
    return mod("match_store").LocalStore(root)
