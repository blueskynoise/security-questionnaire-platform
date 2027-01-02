// What is inside a ZIP, read from its index in the browser so it can be shown before anything is uploaded.
// Only names and sizes are read, nothing is unpacked; the server checks the archive itself on import.

export interface ZipEntry {
  name: string;
  size: number;
}

const END = 0x06054b50;
const ENTRY = 0x02014b50;

/** The files in an archive, or null when its index can't be read here (the server then decides). */
export async function listZip(file: Blob): Promise<ZipEntry[] | null> {
  try {
    const tailAt = Math.max(0, file.size - 65_557); // the longest possible end record
    const tail = new DataView(await file.slice(tailAt).arrayBuffer());
    let end = tail.byteLength - 22;
    while (end >= 0 && tail.getUint32(end, true) !== END) end--;
    if (end < 0) return null;
    const count = tail.getUint16(end + 10, true);
    const size = tail.getUint32(end + 12, true);
    const offset = tail.getUint32(end + 16, true);
    if (count === 0xffff || offset === 0xffffffff || offset + size > file.size) return null; // ZIP64
    const dir = new DataView(await file.slice(offset, offset + size).arrayBuffer());
    const out: ZipEntry[] = [];
    let at = 0;
    for (let i = 0; i < count; i++) {
      if (at + 46 > dir.byteLength || dir.getUint32(at, true) !== ENTRY) return null;
      const utf8 = (dir.getUint16(at + 8, true) & 0x800) !== 0;
      const nameLength = dir.getUint16(at + 28, true);
      const bytes = new Uint8Array(dir.buffer, dir.byteOffset + at + 46, nameLength);
      const name = new TextDecoder(utf8 ? "utf-8" : "latin1").decode(bytes);
      if (!name.endsWith("/") && !isSystemFile(name)) out.push({ name, size: dir.getUint32(at + 24, true) });
      at += 46 + nameLength + dir.getUint16(at + 30, true) + dir.getUint16(at + 32, true);
    }
    return out;
  } catch {
    return null;
  }
}

/** Files an operating system adds to archives and folders. The server skips the same ones. */
export function isSystemFile(name: string): boolean {
  const base = name.slice(name.lastIndexOf("/") + 1);
  return name.startsWith("__MACOSX/") || base.startsWith("._") || base === ".DS_Store" || base === "Thumbs.db";
}
