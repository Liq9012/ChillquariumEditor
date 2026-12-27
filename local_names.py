"""仅在本机解码游戏提供的简体中文物种名。"""
import struct
from compression import zstd

MASK32 = 0xFFFFFFFF


def u32(buf: bytes, off: int) -> int:
    return struct.unpack_from("<I", buf, off)[0]


def decompress_rscc(blob: bytes) -> bytes:
    """解压 Godot .translation 的 RSCC(zstd 分块) 容器。"""
    if blob[:4] != b"RSCC":
        raise ValueError("translation 不是 RSCC 容器")
    block_size = u32(blob, 8)
    uncompressed = u32(blob, 12)
    if not 0 < uncompressed <= 8_000_000 or not 0 < block_size <= 8_000_000:
        raise ValueError("翻译数据长度异常")
    nb = (uncompressed + block_size - 1) // block_size
    sizes = struct.unpack_from("<%dI" % nb, blob, 16)
    pos = 16 + 4 * nb
    out = bytearray()
    for size in sizes:
        chunk = blob[pos : pos + size]
        pos += size
        out += zstd.ZstdDecompressor().decompress(chunk, max_length=block_size + 1)
        if len(out) > uncompressed:
            raise ValueError("翻译数据超长")
    if len(out) != uncompressed:
        raise ValueError("RSCC 解压长度不符：%d != %d" % (len(out), uncompressed))
    return bytes(out)


def parse_optimized_translation(data: bytes):
    """返回 (hash_table, bucket_table, strings, locale)。

    仅解析前四个属性（locale/hash_table/bucket_table/strings），
    与 Godot OptimizedTranslation 的序列化顺序一致。
    """
    if data[:8] != b"\x00" * 8:
        raise ValueError("translation 头部不是预期的 8 个 0")
    class_len = u32(data, 20)
    class_name = data[24 : 24 + class_len]
    if not class_name.startswith(b"OptimizedTranslation"):
        raise ValueError("类名不是 OptimizedTranslation：%r" % class_name)

    # 通过属性名表定位：前面 8 字节分别是 count 和首个名字长度
    marker = data.find(b"resource_local_to_scene\x00")
    if marker < 8:
        raise ValueError("找不到属性名表")
    name_count = u32(data, marker - 8)
    pos = marker - 4  # 指向第一个名字的长度字段
    names: list[str] = []
    if name_count > 4096:
        raise ValueError("属性过多")
    for _ in range(name_count):
        n = u32(data, pos)
        pos += 4
        names.append(data[pos : pos + n - 1].decode("utf-8"))
        pos += n
    if "hash_table" not in names or "strings" not in names:
        raise ValueError("属性名表异常：%r" % names)

    pos += 4  # 跳过外部资源计数
    internal = u32(data, pos)
    pos += 4
    if internal != 1:
        raise ValueError("内部资源数不是 1：%d" % internal)
    path_len = u32(data, pos)
    pos += 4
    pos += path_len
    class_ptr = struct.unpack_from("<Q", data, pos)[0]
    # 属性数位于类名之后的 4 字节对齐处
    prop_count = u32(data, class_ptr + class_len + 4)

    props: dict[str, object] = {}
    p = class_ptr + class_len + 8
    for _ in range(min(4, prop_count)):
        name_idx = u32(data, p)
        p += 4
        typ = u32(data, p)
        p += 4
        name = names[name_idx]
        if typ == 5:  # String
            n = u32(data, p)
            p += 4
            props[name] = data[p : p + n].rstrip(b"\x00").decode("utf-8")
            p += n
        elif typ == 32:  # PackedInt32Array
            n = u32(data, p)
            p += 4
            if n > len(data) // 4:
                raise ValueError("表长度异常")
            props[name] = list(struct.unpack_from("<%di" % n, data, p))
            p += 4 * n
        elif typ == 31:  # PackedByteArray
            n = u32(data, p)
            p += 4
            props[name] = data[p : p + n]
            p += n
        else:
            raise ValueError("未知属性类型 %d（属性 %s）" % (typ, name))

    hash_table = props.get("hash_table")
    bucket_table = props.get("bucket_table")
    strings = props.get("strings")
    locale = props.get("locale", "")
    if not isinstance(hash_table, list) or not isinstance(bucket_table, list) or not isinstance(strings, bytes):
        raise ValueError("translation 缺少 hash_table/bucket_table/strings")
    return hash_table, bucket_table, strings, locale


def godot_hash(seed: int, text: str) -> int:
    if seed == 0:
        seed = 0x1000193
    for b in text.encode("utf-8"):
        seed = ((seed * 0x1000193) & MASK32) ^ b
    return seed


def make_lookup(hash_table, bucket_table, strings):
    ht_n = len(hash_table)

    def lookup(key: str):
        if not key:
            return None
        b = hash_table[godot_hash(0, key) % ht_n]
        if b < 0 or b + 1 >= len(bucket_table):
            return None
        size = bucket_table[b]
        func = bucket_table[b + 1] & MASK32
        h = godot_hash(func, key)
        for j in range(size):
            base = b + 2 + 4 * j
            if (bucket_table[base] & MASK32) == h:
                off = bucket_table[base + 1]
                comp = bucket_table[base + 2] & MASK32
                return strings[off : off + comp].decode("utf-8", "replace").rstrip("\x00")
        return None

    return lookup


def translations(blob, names):
    ht, bt, strings, locale = parse_optimized_translation(decompress_rscc(blob))
    if locale != "zh":
        raise ValueError("翻译语言不符")
    lookup = make_lookup(ht, bt, strings)
    return {name: lookup(name) or name for name in names}
