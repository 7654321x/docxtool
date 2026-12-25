// Browser-only plain-text DOCX adapter. No content is uploaded until the user starts formatting.
const WORD_NS = 'http://schemas.openxmlformats.org/wordprocessingml/2006/main';
const PACKAGE_NS = 'http://schemas.openxmlformats.org/package/2006/relationships';
const OFFICE_REL = 'http://schemas.openxmlformats.org/officeDocument/2006/relationships';
const CONTENT_TYPES_NS = 'http://schemas.openxmlformats.org/package/2006/content-types';
export const MAX_TEXT_CHARS = 500000;

function xmlEscape(text) {
  return String(text).replace(/[&<>"']/g, value => ({
    '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&apos;',
  }[value]));
}

function paragraphXml(line) {
  const parts = line.split('\t').map(part =>
    '<w:r><w:t xml:space="preserve">' + xmlEscape(part) + '</w:t></w:r>',
  );
  return '<w:p>' + parts.join('<w:r><w:tab/></w:r>') + '</w:p>';
}

function textToParts(value) {
  if (typeof value !== 'string' || !value.trim()) throw new Error('请先输入或粘贴需要排版的文字');
  const text = value.replace(/\r\n?/g, '\n');
  if (text.length > MAX_TEXT_CHARS) throw new Error('文字内容过长，请分段处理或上传 Word 文件');
  if (/[\u0000-\u0008\u000b\u000c\u000e-\u001f\ud800-\udfff]/u.test(text)) {
    // Explicitly reject invalid XML chars instead of silently losing user input.
    throw new Error('内容包含无法写入 Word 的控制字符，请先清理后重试');
  }
  const paragraphs = text.split('\n').map(paragraphXml).join('');
  return [
    ['[Content_Types].xml',
      '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>' +
      '<Types xmlns="' + CONTENT_TYPES_NS + '">' +
      '<Default Extension="rels" ContentType="application/vnd.openxmlformats-package.relationships+xml"/>' +
      '<Default Extension="xml" ContentType="application/xml"/>' +
      '<Override PartName="/word/document.xml" ContentType="application/vnd.openxmlformats-officedocument.wordprocessingml.document.main+xml"/>' +
      '<Override PartName="/word/styles.xml" ContentType="application/vnd.openxmlformats-officedocument.wordprocessingml.styles+xml"/>' +
      '</Types>'],
    ['_rels/.rels',
      '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>' +
      '<Relationships xmlns="' + PACKAGE_NS + '">' +
      '<Relationship Id="rId1" Type="' + OFFICE_REL + '/officeDocument" Target="word/document.xml"/>' +
      '</Relationships>'],
    ['word/document.xml',
      '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>' +
      '<w:document xmlns:w="' + WORD_NS + '"><w:body>' + paragraphs +
      '<w:sectPr><w:pgSz w:w="11906" w:h="16838"/>' +
      '<w:pgMar w:top="1440" w:right="1440" w:bottom="1440" w:left="1440"/></w:sectPr>' +
      '</w:body></w:document>'],
    ['word/_rels/document.xml.rels',
      '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>' +
      '<Relationships xmlns="' + PACKAGE_NS + '">' +
      '<Relationship Id="rId1" Type="' + OFFICE_REL + '/styles" Target="styles.xml"/>' +
      '</Relationships>'],
    ['word/styles.xml',
      '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>' +
      '<w:styles xmlns:w="' + WORD_NS + '">' +
      '<w:style w:type="paragraph" w:default="1" w:styleId="Normal">' +
      '<w:name w:val="Normal"/></w:style></w:styles>'],
  ];
}

const crcTable = (() => {
  const table = new Uint32Array(256);
  for (let i = 0; i < 256; i += 1) {
    let crc = i;
    for (let bit = 0; bit < 8; bit += 1) {
      crc = (crc & 1) ? (0xedb88320 ^ (crc >>> 1)) : (crc >>> 1);
    }
    table[i] = crc >>> 0;
  }
  return table;
})();

function crc32(bytes) {
  let result = 0xffffffff;
  for (const byte of bytes) result = crcTable[(result ^ byte) & 255] ^ (result >>> 8);
  return (result ^ 0xffffffff) >>> 0;
}

function zipStored(parts) {
  const encoder = new TextEncoder();
  const entries = parts.map(([name, xml]) => {
    const filename = encoder.encode(name);
    const data = encoder.encode(xml);
    return { filename, data, crc: crc32(data) };
  });
  const localSize = entries.reduce((sum, entry) => sum + 30 + entry.filename.length + entry.data.length, 0);
  const centralSize = entries.reduce((sum, entry) => sum + 46 + entry.filename.length, 0);
  const archive = new Uint8Array(localSize + centralSize + 22);
  const view = new DataView(archive.buffer);
  let position = 0;
  const u16 = (offset, value) => view.setUint16(offset, value, true);
  const u32 = (offset, value) => view.setUint32(offset, value, true);

  for (const entry of entries) {
    entry.offset = position;
    u32(position, 0x04034b50);
    u16(position + 4, 20); // ZIP version 2.0
    u16(position + 8, 0); // stored, no compression
    u32(position + 14, entry.crc);
    u32(position + 18, entry.data.length);
    u32(position + 22, entry.data.length);
    u16(position + 26, entry.filename.length);
    position += 30;
    archive.set(entry.filename, position);
    position += entry.filename.length;
    archive.set(entry.data, position);
    position += entry.data.length;
  }

  const centralStart = position;
  for (const entry of entries) {
    u32(position, 0x02014b50);
    u16(position + 4, 20);
    u16(position + 6, 20);
    u32(position + 16, entry.crc);
    u32(position + 20, entry.data.length);
    u32(position + 24, entry.data.length);
    u16(position + 28, entry.filename.length);
    u32(position + 42, entry.offset);
    position += 46;
    archive.set(entry.filename, position);
    position += entry.filename.length;
  }

  u32(position, 0x06054b50);
  u16(position + 8, entries.length);
  u16(position + 10, entries.length);
  u32(position + 12, centralSize);
  u32(position + 16, centralStart);
  return archive;
}

export function makeTextDocx(value, { maxSizeMb = 10 } = {}) {
  const bytes = zipStored(textToParts(value));
  if (bytes.length > maxSizeMb * 1024 * 1024) {
    throw new Error('生成的 Word 文件超过上传上限，请减少文字或分段处理');
  }
  return new File([bytes], '粘贴文稿.docx', {
    type: 'application/vnd.openxmlformats-officedocument.wordprocessingml.document',
  });
}

export function previewPlainText(value) {
  return String(value ?? '').replace(/\r\n?/g, '\n').split('\n').slice(0, 160);
}
