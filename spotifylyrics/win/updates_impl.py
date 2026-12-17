"""What "signed by the same developer" means on Windows, and how to swap builds.

The half of updating that could not be shared. `core.updates` asks the feed
and compares version numbers; this decides whether the thing that came back
is allowed to run.

That check is not a formality — it is the only thing standing between a
hijacked feed and handing this PC somebody else's program to run. macOS
answers it with codesign and a Team ID. Windows answers it with
Authenticode: `WinVerifyTrust` says whether the signature is valid and
chains to a trusted root, and the certificate's subject says who signed it.
Both have to agree with the running build before anything is installed.
"""

import ctypes
import os
import shutil
import subprocess
import sys
import tempfile
import urllib.request
import zipfile
from ctypes import wintypes

from ..core import safety

WTD_UI_NONE = 2
WTD_REVOKE_WHOLECHAIN = 1
WTD_CHOICE_FILE = 1
WTD_STATEACTION_VERIFY = 1
WTD_STATEACTION_CLOSE = 2
WTD_SAFER_FLAG = 0x100

WINTRUST_ACTION_GENERIC_VERIFY_V2 = "{00AAC56B-CD44-11d0-8CC2-00C04FC295EE}"

CERT_NAME_SIMPLE_DISPLAY_TYPE = 4
ENCODING = 0x00000001 | 0x00010000       # X509_ASN | PKCS_7_ASN


class GUID(ctypes.Structure):
    _fields_ = [("Data1", wintypes.DWORD), ("Data2", wintypes.WORD),
                ("Data3", wintypes.WORD), ("Data4", ctypes.c_byte * 8)]


class WINTRUST_FILE_INFO(ctypes.Structure):
    _fields_ = [("cbStruct", wintypes.DWORD),
                ("pcwszFilePath", wintypes.LPCWSTR),
                ("hFile", wintypes.HANDLE),
                ("pgKnownSubject", ctypes.c_void_p)]


class WINTRUST_DATA(ctypes.Structure):
    _fields_ = [("cbStruct", wintypes.DWORD),
                ("pPolicyCallbackData", ctypes.c_void_p),
                ("pSIPClientData", ctypes.c_void_p),
                ("dwUIChoice", wintypes.DWORD),
                ("fdwRevocationChecks", wintypes.DWORD),
                ("dwUnionChoice", wintypes.DWORD),
                ("pFile", ctypes.POINTER(WINTRUST_FILE_INFO)),
                ("dwStateAction", wintypes.DWORD),
                ("hWVTStateData", wintypes.HANDLE),
                ("pwszURLReference", wintypes.LPWSTR),
                ("dwProvFlags", wintypes.DWORD),
                ("dwUIContext", wintypes.DWORD),
                ("pSignatureSettings", ctypes.c_void_p)]


def current_version():
    """The running build's version, or None when running from source.

    Read from the file's own version resource rather than from a constant
    compiled in, so it cannot disagree with what the shell shows in the
    file's properties — the same reason the Mac reads its Info.plist.
    """
    if not getattr(sys, "frozen", False):
        return None
    return file_version(sys.executable)


def file_version(path):
    """The FileVersion string out of a PE file's version resource."""
    try:
        version = ctypes.WinDLL("version", use_last_error=True)
        size = version.GetFileVersionInfoSizeW(path, None)
        if not size:
            return None
        buffer = ctypes.create_string_buffer(size)
        if not version.GetFileVersionInfoW(path, 0, size, buffer):
            return None

        block = ctypes.c_void_p()
        length = wintypes.UINT()
        # The language/codepage the strings are filed under has to be read
        # first; assuming 040904b2 works for most builds and silently
        # returns nothing for the rest.
        if not version.VerQueryValueW(buffer, "\\VarFileInfo\\Translation",
                                      ctypes.byref(block),
                                      ctypes.byref(length)) or not length.value:
            return None
        lang, codepage = ctypes.cast(
            block, ctypes.POINTER(wintypes.WORD * 2)).contents
        key = f"\\StringFileInfo\\{lang:04x}{codepage:04x}\\FileVersion"

        if not version.VerQueryValueW(buffer, key, ctypes.byref(block),
                                      ctypes.byref(length)):
            return None
        return ctypes.wstring_at(block, length.value).strip("\x00") or None
    except Exception:
        return None


def _guid(text):
    ole32 = ctypes.WinDLL("ole32")
    guid = GUID()
    if ole32.CLSIDFromString(text, ctypes.byref(guid)) != 0:
        raise OSError("bad GUID")
    return guid


def verify_signature(path):
    """Whether Windows itself trusts this file's Authenticode signature.

    Nothing here is our own opinion: the whole question is handed to
    WinVerifyTrust with the UI suppressed and revocation checked across the
    chain, and a zero return is the only thing accepted. An expired
    certificate, a broken chain, an unsigned file and a tampered file all
    come back non-zero and are all refused.
    """
    try:
        wintrust = ctypes.WinDLL("wintrust", use_last_error=True)
        action = _guid(WINTRUST_ACTION_GENERIC_VERIFY_V2)

        file_info = WINTRUST_FILE_INFO()
        file_info.cbStruct = ctypes.sizeof(WINTRUST_FILE_INFO)
        file_info.pcwszFilePath = path

        data = WINTRUST_DATA()
        data.cbStruct = ctypes.sizeof(WINTRUST_DATA)
        data.dwUIChoice = WTD_UI_NONE
        data.fdwRevocationChecks = WTD_REVOKE_WHOLECHAIN
        data.dwUnionChoice = WTD_CHOICE_FILE
        data.pFile = ctypes.pointer(file_info)
        data.dwStateAction = WTD_STATEACTION_VERIFY
        data.dwProvFlags = WTD_SAFER_FLAG

        result = wintrust.WinVerifyTrust(
            wintypes.HWND(0), ctypes.byref(action), ctypes.byref(data))

        data.dwStateAction = WTD_STATEACTION_CLOSE
        wintrust.WinVerifyTrust(
            wintypes.HWND(0), ctypes.byref(action), ctypes.byref(data))
        return result == 0
    except Exception as error:
        safety.log(f"[업데이트] 서명을 확인하지 못했습니다: {error}")
        return False


def publisher(path):
    """Who signed the file at `path` — the counterpart of the Mac's Team ID.

    The certificate's simple display name. Comparing the whole subject
    string would be stricter than it looks: it changes when a company
    renews with different address fields, which would refuse a perfectly
    legitimate update.
    """
    try:
        crypt32 = ctypes.WinDLL("crypt32", use_last_error=True)
        CERT_QUERY_OBJECT_FILE = 1
        CERT_QUERY_CONTENT_FLAG_ALL = 0x3FFE
        CERT_QUERY_FORMAT_FLAG_ALL = 0xE

        store = wintypes.HANDLE()
        message = wintypes.HANDLE()
        if not crypt32.CryptQueryObject(
            CERT_QUERY_OBJECT_FILE, wintypes.LPCWSTR(path),
            CERT_QUERY_CONTENT_FLAG_ALL, CERT_QUERY_FORMAT_FLAG_ALL, 0,
            None, None, None, ctypes.byref(store), ctypes.byref(message), None
        ):
            return None

        try:
            size = wintypes.DWORD()
            if not crypt32.CryptMsgGetParam(message, 6, 0, None,
                                            ctypes.byref(size)):
                return None
            blob = ctypes.create_string_buffer(size.value)
            if not crypt32.CryptMsgGetParam(message, 6, 0, blob,
                                            ctypes.byref(size)):
                return None

            context = crypt32.CertFindCertificateInStore(
                store, ENCODING, 0, 11, blob, None)   # CERT_FIND_SUBJECT_CERT
            if not context:
                return None
            try:
                length = crypt32.CertGetNameStringW(
                    context, CERT_NAME_SIMPLE_DISPLAY_TYPE, 0, None, None, 0)
                if length <= 1:
                    return None
                name = ctypes.create_unicode_buffer(length)
                crypt32.CertGetNameStringW(
                    context, CERT_NAME_SIMPLE_DISPLAY_TYPE, 0, None,
                    name, length)
                return name.value or None
            finally:
                crypt32.CertFreeCertificateContext(context)
        finally:
            crypt32.CertCloseStore(store, 0)
            crypt32.CryptMsgClose(message)
    except Exception as error:
        safety.log(f"[업데이트] 서명자를 확인하지 못했습니다: {error}")
        return None


def download_and_stage(release):
    """Fetch the new build and check it before it is allowed anywhere.

    Returns the path of a verified folder ready to swap in, or None.
    """
    if not getattr(sys, "frozen", False):
        return None
    workspace = tempfile.mkdtemp(prefix="spotifylyrics-update-")
    archive = os.path.join(workspace, "update.zip")

    try:
        with urllib.request.urlopen(release["url"], timeout=120) as response:
            with open(archive, "wb") as fh:
                shutil.copyfileobj(response, fh)

        unpacked = os.path.join(workspace, "unpacked")
        with zipfile.ZipFile(archive) as bundle:
            # A zip is allowed to name "../../windows/system32/..." and
            # Python will happily write it. Every member is checked to land
            # inside the folder we chose before anything is extracted.
            for member in bundle.namelist():
                target = os.path.realpath(os.path.join(unpacked, member))
                if not target.startswith(os.path.realpath(unpacked) + os.sep):
                    safety.log("[업데이트] 압축 파일에 이상한 경로가 "
                               "있어 취소했습니다")
                    return None
            bundle.extractall(unpacked)

        fresh = _find_executable(unpacked)
        if fresh is None:
            safety.log("[업데이트] 내려받은 파일에 앱이 없습니다")
            return None

        # The whole safety of this rests here. An unsigned or differently
        # signed build is refused, so a hijacked feed cannot hand us
        # somebody else's program.
        if not verify_signature(fresh):
            safety.log("[업데이트] 서명이 올바르지 않아 취소했습니다")
            return None

        # Unknown counts as different. Read as `!=` alone, two unreadable
        # signatures both come back None, compare equal, and the one check
        # standing between a hijacked feed and running its code quietly
        # passes.
        mine, theirs = publisher(sys.executable), publisher(fresh)
        if mine is None or theirs is None or mine != theirs:
            safety.log("[업데이트] 서명한 개발자를 확인할 수 없어 취소했습니다"
                       if mine is None or theirs is None else
                       "[업데이트] 서명한 개발자가 달라 취소했습니다")
            return None

        return os.path.dirname(fresh)
    except Exception as error:
        safety.log(f"[업데이트] 내려받기 실패: {error}")
        return None


def _find_executable(root):
    for base, _dirs, files in os.walk(root):
        for name in files:
            if name.lower() == "spotifylyrics.exe":
                return os.path.join(base, name)
    return None


def install(staged):
    """Swap the verified build in and relaunch. Does not return normally.

    A running .exe cannot be overwritten on Windows, and the folder beside
    it is locked by our own loaded DLLs — so the swap is handed to a small
    batch script that waits for this process to exit first. The Mac does
    the same thing with a shell script and `ditto`, for the same reason.
    """
    if not getattr(sys, "frozen", False) or not staged:
        return False
    current = os.path.dirname(sys.executable)
    script = os.path.join(tempfile.gettempdir(), "spotifylyrics-update.cmd")

    try:
        with open(script, "w", encoding="utf-8") as fh:
            fh.write(
                "@echo off\r\n"
                # Wait for this process to let go of its own files. ping is
                # used rather than timeout because timeout refuses to run
                # when stdin is redirected, which it is here.
                "ping -n 3 127.0.0.1 >nul\r\n"
                f'robocopy "{staged}" "{current}" /MIR /NFL /NDL /NJH /NJS '
                f'/NC /NS /NP >nul\r\n'
                f'start "" "{sys.executable}"\r\n'
                f'del "%~f0"\r\n'
            )
        subprocess.Popen(
            ["cmd", "/c", script],
            creationflags=0x08000000 | 0x00000008,   # NO_WINDOW | NEW_GROUP
            close_fds=True,
        )
        return True
    except Exception as error:
        safety.log(f"[업데이트] 설치 준비 실패: {error}")
        return False
