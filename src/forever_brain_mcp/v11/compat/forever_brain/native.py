"""Ed25519 and AES-256-GCM. Darwin uses its system BoringSSL; other systems use OpenSSL 3."""
import ctypes as C
import ctypes.util
import sys
from functools import lru_cache

P = C.c_void_p
Z = C.c_size_t
I = C.c_int
U = C.c_uint8
mac = sys.platform == "darwin"
lib = C.CDLL("/usr/lib/libboringssl.dylib" if mac else
             (ctypes.util.find_library("crypto") or "libcrypto.so.3"))


def bind(name, result, *args):
    fn = getattr(lib, name)
    fn.restype, fn.argtypes = result, args
    return fn


def buf(size):
    return C.create_string_buffer(size)


if mac:
    keypair = bind("ED25519_keypair_from_seed", None, P, P, P)
    edsign = bind("ED25519_sign", I, P, P, Z, P)
    edverify = bind("ED25519_verify", I, P, Z, P, P)
    common = C.CDLL("/usr/lib/system/libcommonCrypto.dylib")
    aops = [getattr(common, "CCCryptorGCMOneshot" + name) for name in ("Decrypt", "Encrypt")]
    for op in aops:
        op.restype = I
        op.argtypes = [C.c_uint, P, Z, P, Z, P, Z, P, Z, P, P, Z]
else:
    rawpriv = bind("EVP_PKEY_new_raw_private_key_ex", P, P, P, P, P, Z)
    rawpub = bind("EVP_PKEY_new_raw_public_key_ex", P, P, P, P, P, Z)
    getpub = bind("EVP_PKEY_get_raw_public_key", I, P, P, C.POINTER(Z))
    pfree = bind("EVP_PKEY_free", None, P)
    mdnew = bind("EVP_MD_CTX_new", P)
    mdfree = bind("EVP_MD_CTX_free", None, P)
    sinit = bind("EVP_DigestSignInit", I, P, P, P, P, P)
    vinit = bind("EVP_DigestVerifyInit", I, P, P, P, P, P)
    srun = bind("EVP_DigestSign", I, P, P, C.POINTER(Z), P, Z)
    vrun = bind("EVP_DigestVerify", I, P, P, Z, P, Z)
    ctxnew = bind("EVP_CIPHER_CTX_new", P)
    ctxfree = bind("EVP_CIPHER_CTX_free", None, P)
    aes = bind("EVP_aes_256_gcm", P)
    cinit = bind("EVP_CipherInit_ex", I, P, P, P, P, P, I)
    update = bind("EVP_CipherUpdate", I, P, P, C.POINTER(I), P, I)
    final = bind("EVP_CipherFinal_ex", I, P, P, C.POINTER(I))
    ctrl = bind("EVP_CIPHER_CTX_ctrl", I, P, I, I, P)


def need(ok):
    if not ok:
        raise ValueError("cryptographic authentication failed")


def ed(action, key, msg=b"", sig=b""):
    need(len(key) == 32 and (action != "verify" or len(sig) == 64))
    pk, sk, out = buf(32), buf(64), buf(64)
    if mac:
        if action == "verify":
            return edverify(msg, len(msg), sig, key) == 1
        keypair(pk, sk, key)
        if action == "public":
            return pk.raw
        need(edsign(out, msg, len(msg), sk))
        return out.raw
    maker = rawpub if action == "verify" else rawpriv
    pkey = maker(None, b"ED25519", None, key, 32)
    need(pkey)
    ctx = mdnew()
    try:
        need(ctx)
        size = Z(32 if action == "public" else 64)
        if action == "public":
            need(getpub(pkey, pk, C.byref(size)))
            return pk.raw
        if action == "sign":
            need(sinit(ctx, None, None, None, pkey))
            need(srun(ctx, out, C.byref(size), msg, len(msg)))
            return out.raw
        need(vinit(ctx, None, None, None, pkey))
        return vrun(ctx, sig, 64, msg, len(msg)) == 1
    finally:
        mdfree(ctx)
        pfree(pkey)


def public(seed):
    return ed("public", seed)


def sign(seed, msg):
    return ed("sign", seed, msg)


@lru_cache(maxsize=8192)
def verify(key, msg, sig):
    return ed("verify", key, msg, sig)


def aead(encrypt, key, nonce, data, aad):
    need(len(key) == 32 and len(nonce) == 12 and (encrypt or len(data) >= 16))
    out = buf(len(data) + 16)
    if mac:
        body = data if encrypt else data[:-16]
        tag = buf(16) if encrypt else C.create_string_buffer(data[-16:], 16)
        need(aops[int(encrypt)](0, key, 32, nonce, 12, aad, len(aad), body, len(body),
                                out, tag, 16) == 0)
        return out.raw[:len(body)] + (tag.raw if encrypt else b"")
    ctx = ctxnew()
    need(ctx)
    try:
        size = I()
        need(cinit(ctx, aes(), None, key, nonce, int(encrypt)))
        need(update(ctx, None, C.byref(size), aad, len(aad)))
        body = data if encrypt else data[:-16]
        need(update(ctx, out, C.byref(size), body, len(body)))
        used = size.value
        if not encrypt:
            need(ctrl(ctx, 0x11, 16, data[-16:]))
        need(final(ctx, C.byref(out, used), C.byref(size)))
        result = out.raw[:used + size.value]
        if encrypt:
            tag = buf(16)
            need(ctrl(ctx, 0x10, 16, tag))
            result += tag.raw
        return result
    finally:
        ctxfree(ctx)
