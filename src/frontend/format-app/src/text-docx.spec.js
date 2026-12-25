import { describe, expect, it } from 'vitest';
import { makeTextDocx, MAX_TEXT_CHARS, previewPlainText } from './text-docx.js';

async function readFileBytes(file) {
  return await new Promise((resolve, reject) => {
    const reader = new FileReader();
    reader.onload = () => resolve(new Uint8Array(reader.result));
    reader.onerror = () => reject(reader.error);
    reader.readAsArrayBuffer(file);
  });
}

function unzipStoredEntries(bytes) {
  const view = new DataView(bytes.buffer, bytes.byteOffset, bytes.byteLength);
  const decoder = new TextDecoder();
  const files = new Map();
  let pos = 0;
  while (pos < bytes.length && view.getUint32(pos, true) === 0x04034b50) {
    const compressedSize = view.getUint32(pos + 18, true);
    const nameLength = view.getUint16(pos + 26, true);
    const extraLength = view.getUint16(pos + 28, true);
    const name = decoder.decode(bytes.slice(pos + 30, pos + 30 + nameLength));
    const payload = pos + 30 + nameLength + extraLength;
    files.set(name, decoder.decode(bytes.slice(payload, payload + compressedSize)));
    pos = payload + compressedSize;
  }
  return files;
}

describe('browser plain-text DOCX adapter', () => {
  it('makes a valid OOXML ZIP with paragraphs, XML escaping and blank lines', async () => {
    const file = makeTextDocx('关于 <公文> & 协作\n\n正文\t说明\n尾行😀');
    expect(file.name).toBe('粘贴文稿.docx');
    expect(file.size).toBeGreaterThan(0);
    const bytes = await readFileBytes(file);
    expect(new DataView(bytes.buffer).getUint32(0, true)).toBe(0x04034b50);
    const parts = unzipStoredEntries(bytes);
    expect([...parts.keys()]).toEqual([
      '[Content_Types].xml', '_rels/.rels', 'word/document.xml',
      'word/_rels/document.xml.rels', 'word/styles.xml',
    ]);
    const documentXml = parts.get('word/document.xml');
    expect(documentXml).toContain('关于 &lt;公文&gt; &amp; 协作');
    expect(documentXml).toContain('<w:tab/>');
    expect(documentXml.match(/<w:p>/g)).toHaveLength(4);
    for (const xml of parts.values()) {
      expect(new DOMParser().parseFromString(xml, 'application/xml').querySelector('parsererror')).toBeNull();
    }
  });

  it('rejects empty, invalid XML controls, overly long text and oversized exports', () => {
    expect(() => makeTextDocx('  \n  ')).toThrow('输入或粘贴');
    expect(() => makeTextDocx('abc\u0000def')).toThrow('控制字符');
    expect(() => makeTextDocx('x'.repeat(MAX_TEXT_CHARS + 1))).toThrow('过长');
    expect(() => makeTextDocx('abc', { maxSizeMb: 0.0001 })).toThrow('超过上传上限');
  });

  it('previews a maximum of 160 lines without modifying input', () => {
    const lines = Array.from({ length: 200 }, (_, i) => String(i)).join('\r\n');
    expect(previewPlainText(lines)).toHaveLength(160);
    expect(previewPlainText(lines)[1]).toBe('1');
  });
});
