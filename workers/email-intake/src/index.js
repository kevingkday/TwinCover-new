import PostalMime from 'postal-mime';

const LIVE_WEBHOOK_TIMEOUT_MS = 12000;
const MIN_INLINE_IMAGE_BYTES = 10 * 1024; // 10KB threshold for signature logos
const MAX_SIGNATURE_LOGO_BYTES = 60 * 1024; // 60KB threshold for Outlook/Gmail inline image001.png logos
const SIGNATURE_LOGO_REGEX = /^(image\d{3}|outlook-[a-z0-9_-]+)\.(png|jpe?g|gif)$/i;
const ALWAYS_KEEP_EXTENSIONS = new Set(['.pdf', '.docx', '.doc', '.xlsx', '.xls', '.csv']);
const ALWAYS_KEEP_MIMES = new Set([
  'application/pdf',
  'application/vnd.openxmlformats-officedocument.wordprocessingml.document',
  'application/msword',
  'application/vnd.openxmlformats-officedocument.spreadsheetml.sheet',
  'application/vnd.ms-excel',
  'text/csv',
]);

function jsonResponse(data, status = 200) {
  return new Response(JSON.stringify(data), {
    status,
    headers: {
      'Content-Type': 'application/json',
      'Cache-Control': 'no-store',
    },
  });
}

function timingSafeEqualString(a, b) {
  const enc = new TextEncoder();
  const aBytes = enc.encode(String(a || ''));
  const bBytes = enc.encode(String(b || ''));
  if (aBytes.length !== bBytes.length || aBytes.length === 0) {
    return false;
  }
  let diff = 0;
  for (let i = 0; i < aBytes.length; i += 1) {
    diff |= aBytes[i] ^ bBytes[i];
  }
  return diff === 0;
}

function uint8ArrayToBase64(bytes) {
  const arr = bytes instanceof Uint8Array ? bytes : new Uint8Array(bytes);
  let binary = '';
  const chunkSize = 0x8000;
  for (let i = 0; i < arr.length; i += chunkSize) {
    binary += String.fromCharCode(...arr.subarray(i, i + chunkSize));
  }
  return btoa(binary);
}

function htmlToCleanText(html) {
  if (!html) return '';
  return String(html)
    .replace(/<style[\s\S]*?<\/style>/gi, ' ')
    .replace(/<script[\s\S]*?<\/script>/gi, ' ')
    .replace(/<(br|\/p|\/div|\/li|\/tr|\/h[1-6])\s*\/?>/gi, '\n')
    .replace(/<[^>]+>/g, ' ')
    .replace(/&nbsp;/gi, ' ')
    .replace(/&amp;/gi, '&')
    .replace(/&lt;/gi, '<')
    .replace(/&gt;/gi, '>')
    .replace(/&quot;/gi, '"')
    .replace(/&#39;/gi, "'")
    .replace(/[ \t]+\n/g, '\n')
    .replace(/\n{3,}/g, '\n\n')
    .replace(/[ \t]{2,}/g, ' ')
    .trim();
}

function parseRecipientAddress(toAddress) {
  const raw = String(toAddress || '').trim().toLowerCase();
  const angleMatch = raw.match(/<([^>]+)>/);
  const email = (angleMatch ? angleMatch[1] : raw).trim();
  const atIdx = email.indexOf('@');
  if (atIdx === -1) return null;

  const localPart = email.slice(0, atIdx);
  const domain = email.slice(atIdx + 1);
  let intakeAlias = localPart;
  let dealSubmissionId = null;

  const plusIdx = localPart.indexOf('+');
  if (plusIdx !== -1) {
    intakeAlias = localPart.slice(0, plusIdx);
    const tag = localPart.slice(plusIdx + 1);
    const dealMatch = tag.match(/^(?:f|file-|ref-|sub|deal-)(\d+)$/i);
    if (dealMatch) {
      dealSubmissionId = parseInt(dealMatch[1], 10);
    }
  }

  return { email, domain, intakeAlias, dealSubmissionId };
}

function getFileExtension(filename) {
  const name = String(filename || '').toLowerCase();
  const dot = name.lastIndexOf('.');
  return dot >= 0 ? name.slice(dot) : '';
}

function shouldKeepAttachment(att) {
  const filename = att.filename || 'attachment.bin';
  const ext = getFileExtension(filename);
  const mime = String(att.mimeType || 'application/octet-stream').toLowerCase();
  const byteLength = att.content?.byteLength || att.content?.length || 0;

  if (byteLength === 0) return false;
  if (ALWAYS_KEEP_EXTENSIONS.has(ext) || ALWAYS_KEEP_MIMES.has(mime)) {
    return true;
  }

  const isInline = String(att.disposition || '').toLowerCase() === 'inline' || Boolean(att.contentId);
  if (isInline && SIGNATURE_LOGO_REGEX.test(filename) && byteLength < MAX_SIGNATURE_LOGO_BYTES) {
    return false;
  }
  if (isInline && byteLength < MIN_INLINE_IMAGE_BYTES) {
    return false;
  }
  if (mime.startsWith('image/') && byteLength < MIN_INLINE_IMAGE_BYTES) {
    return false;
  }
  return true;
}

function normalizeAddressList(list) {
  if (!Array.isArray(list)) return [];
  const out = [];
  for (const item of list) {
    if (typeof item === 'string' && item.trim()) {
      out.push(item.trim());
    } else if (item && item.address) {
      out.push(item.address.trim());
    }
  }
  return out;
}

function getHeaderValue(parsed, headerName) {
  const target = headerName.toLowerCase();
  const headers = Array.isArray(parsed.headers) ? parsed.headers : [];
  for (const h of headers) {
    if (String(h.key || '').toLowerCase() === target && h.value) {
      return String(h.value).trim();
    }
  }
  return null;
}

function parseReferencesHeader(refHeader) {
  if (!refHeader) return [];
  return String(refHeader)
    .split(/\s+/)
    .map((s) => s.trim())
    .filter(Boolean);
}

async function ensureQueueTable(env) {
  await env.DB.prepare(`
    CREATE TABLE IF NOT EXISTS edge_intake_queue (
      id TEXT PRIMARY KEY,
      intake_alias TEXT NOT NULL,
      deal_submission_id INTEGER,
      message_id TEXT NOT NULL UNIQUE,
      payload_json TEXT NOT NULL,
      attachments_r2_json TEXT,
      status TEXT NOT NULL DEFAULT 'queued',
      error_message TEXT,
      created_at TIMESTAMP NOT NULL DEFAULT CURRENT_TIMESTAMP,
      acked_at TIMESTAMP
    )
  `).run();
}

async function bufferToEdgeQueue(env, payload, rawAttachments, errorMessage) {
  await ensureQueueTable(env);
  const queueId = `eq_${crypto.randomUUID().replace(/-/g, '').slice(0, 16)}`;
  const r2Refs = [];

  if (env.INTAKE_BUFFER_R2 && rawAttachments.length > 0) {
    for (let i = 0; i < rawAttachments.length; i += 1) {
      const att = rawAttachments[i];
      const safeName = String(att.filename || `attachment_${i}.bin`).replace(/[^a-zA-Z0-9._-]/g, '_');
      const r2Key = `intake-buffer/${queueId}/${i}_${safeName}`;
      await env.INTAKE_BUFFER_R2.put(r2Key, att.bytes, {
        httpMetadata: { contentType: att.content_type || 'application/octet-stream' },
        customMetadata: { filename: att.filename, queue_id: queueId },
      });
      r2Refs.push({
        r2_key: r2Key,
        filename: att.filename,
        content_type: att.content_type,
        size: att.size,
      });
    }
  }

  const payloadWithoutBase64 = {
    ...payload,
    attachments: [],
  };

  await env.DB.prepare(`
    INSERT OR IGNORE INTO edge_intake_queue
      (id, intake_alias, deal_submission_id, message_id, payload_json, attachments_r2_json, status, error_message)
    VALUES (?, ?, ?, ?, ?, ?, 'queued', ?)
  `)
    .bind(
      queueId,
      payload.intake_alias,
      payload.deal_submission_id ?? null,
      payload.message_id,
      JSON.stringify(payloadWithoutBase64),
      JSON.stringify(r2Refs),
      String(errorMessage || 'Sovereign API unreachable').slice(0, 500)
    )
    .run();

  console.log(
    JSON.stringify({
      event: 'intake_buffered_offline',
      queue_id: queueId,
      intake_alias: payload.intake_alias,
      message_id: payload.message_id,
      r2_attachments: r2Refs.length,
      reason: errorMessage,
    })
  );
  return queueId;
}

async function deliverToSovereignApi(env, payload) {
  const baseUrl = String(env.SOVEREIGN_API_URL || '').replace(/\/+$/, '');
  if (!baseUrl) {
    throw new Error('SOVEREIGN_API_URL is not configured');
  }
  const headers = {
    'Content-Type': 'application/json',
    'X-TwinCover-Intake-Secret': env.INTAKE_WEBHOOK_SECRET || '',
  };
  if (env.CF_ACCESS_CLIENT_ID && env.CF_ACCESS_CLIENT_SECRET) {
    headers['CF-Access-Client-Id'] = env.CF_ACCESS_CLIENT_ID;
    headers['CF-Access-Client-Secret'] = env.CF_ACCESS_CLIENT_SECRET;
  }

  const resp = await fetch(`${baseUrl}/api/intake/webhook`, {
    method: 'POST',
    headers,
    body: JSON.stringify(payload),
    signal: AbortSignal.timeout(LIVE_WEBHOOK_TIMEOUT_MS),
  });

  if (!resp.ok) {
    const bodySnippet = await resp.text().catch(() => '');
    throw new Error(`Sovereign API ${resp.status}: ${bodySnippet.slice(0, 200)}`);
  }
  return resp;
}

export default {
  async email(message, env, ctx) {
    const expectedDomain = String(env.INTAKE_EMAIL_DOMAIN || 'twincover.com').trim().toLowerCase();
    const recipient = parseRecipientAddress(message.to);
    if (!recipient || !recipient.intakeAlias || recipient.domain !== expectedDomain) {
      message.setReject('Unknown intake address');
      return;
    }

    // Validate intake_alias against Cloudflare D1 (twincover-db)
    const userRow = await env.DB.prepare('SELECT id, email, intake_alias FROM users WHERE intake_alias = ?')
      .bind(recipient.intakeAlias)
      .first();

    if (!userRow) {
      console.log(
        JSON.stringify({
          event: 'intake_rejected_unknown_alias',
          to: message.to,
          alias: recipient.intakeAlias,
        })
      );
      message.setReject('Unknown intake address');
      return;
    }

    const rawBuffer = await new Response(message.raw).arrayBuffer();
    const parser = new PostalMime();
    const parsed = await parser.parse(rawBuffer);

    const messageId =
      parsed.messageId ||
      getHeaderValue(parsed, 'message-id') ||
      `<cf-${crypto.randomUUID()}@${expectedDomain}>`;
    const inReplyTo = parsed.inReplyTo || getHeaderValue(parsed, 'in-reply-to') || null;
    const references = parseReferencesHeader(parsed.references || getHeaderValue(parsed, 'references'));

    const fromAddress = parsed.from?.address || message.from || 'unknown@sender.invalid';
    const fromName = parsed.from?.name || null;
    const toAddresses = normalizeAddressList(parsed.to);
    if (toAddresses.length === 0 && message.to) {
      toAddresses.push(message.to);
    }
    const ccAddresses = normalizeAddressList(parsed.cc);
    const subject = parsed.subject || '(No Subject)';
    const bodyText = (parsed.text && parsed.text.trim()) || htmlToCleanText(parsed.html) || '';
    const receivedAt = parsed.date ? new Date(parsed.date).toISOString() : new Date().toISOString();

    const rawAttachments = [];
    const webhookAttachments = [];
    for (const att of parsed.attachments || []) {
      if (!shouldKeepAttachment(att)) continue;
      const bytes = att.content instanceof Uint8Array ? att.content : new Uint8Array(att.content);
      const filename = att.filename || 'attachment.bin';
      const contentType = att.mimeType || 'application/octet-stream';
      rawAttachments.push({
        filename,
        content_type: contentType,
        size: bytes.byteLength,
        bytes,
      });
      webhookAttachments.push({
        filename,
        content_type: contentType,
        size: bytes.byteLength,
        content_base64: uint8ArrayToBase64(bytes),
      });
    }

    const payload = {
      intake_alias: recipient.intakeAlias,
      deal_submission_id: recipient.dealSubmissionId,
      message_id: messageId,
      in_reply_to: inReplyTo,
      references,
      from_address: fromAddress,
      from_name: fromName,
      to_addresses: toAddresses,
      cc_addresses: ccAddresses,
      subject,
      body_text: bodyText,
      received_at: receivedAt,
      attachments: webhookAttachments,
    };

    try {
      const resp = await deliverToSovereignApi(env, payload);
      console.log(
        JSON.stringify({
          event: 'intake_delivered_live',
          status: resp.status,
          intake_alias: recipient.intakeAlias,
          message_id: messageId,
          attachments: webhookAttachments.length,
        })
      );
    } catch (err) {
      await bufferToEdgeQueue(env, payload, rawAttachments, err?.message || String(err));
    }
  },

  async fetch(request, env) {
    const url = new URL(request.url);
    const secretHeader = request.headers.get('X-TwinCover-Intake-Secret') || '';

    if (url.pathname === '/health' && request.method === 'GET') {
      return jsonResponse({ status: 'ok', service: 'twincover-email-intake' });
    }

    if (!env.INTAKE_WEBHOOK_SECRET || !timingSafeEqualString(secretHeader, env.INTAKE_WEBHOOK_SECRET)) {
      return jsonResponse({ detail: 'Unauthorized' }, 401);
    }

    await ensureQueueTable(env);

    // GET /queue/pending — drain offline-buffered emails back to the local Sovereign Node
    if (url.pathname === '/queue/pending' && request.method === 'GET') {
      const limit = Math.min(25, Math.max(1, parseInt(url.searchParams.get('limit') || '10', 10)));
      const { results } = await env.DB.prepare(
        "SELECT * FROM edge_intake_queue WHERE status = 'queued' ORDER BY created_at ASC LIMIT ?"
      )
        .bind(limit)
        .all();

      const items = [];
      for (const row of results || []) {
        let payload = {};
        try {
          payload = JSON.parse(row.payload_json || '{}');
        } catch {
          payload = {};
        }

        let r2Refs = [];
        try {
          r2Refs = JSON.parse(row.attachments_r2_json || '[]');
        } catch {
          r2Refs = [];
        }

        const hydratedAttachments = [];
        if (env.INTAKE_BUFFER_R2 && Array.isArray(r2Refs)) {
          for (const ref of r2Refs) {
            const obj = await env.INTAKE_BUFFER_R2.get(ref.r2_key);
            if (!obj) continue;
            const buf = await obj.arrayBuffer();
            hydratedAttachments.push({
              filename: ref.filename,
              content_type: ref.content_type || 'application/octet-stream',
              size: buf.byteLength,
              content_base64: uint8ArrayToBase64(new Uint8Array(buf)),
            });
          }
        }

        payload.attachments = hydratedAttachments;
        items.push({
          queue_id: row.id,
          created_at: row.created_at,
          payload,
        });
      }

      return jsonResponse({ count: items.length, items });
    }

    // POST /queue/{id}/ack — mark buffered email acknowledged and purge R2 buffer objects
    const ackMatch = url.pathname.match(/^\/queue\/([^/]+)\/ack$/);
    if (ackMatch && request.method === 'POST') {
      const queueId = decodeURIComponent(ackMatch[1]);
      const row = await env.DB.prepare('SELECT * FROM edge_intake_queue WHERE id = ?')
        .bind(queueId)
        .first();
      if (!row) {
        return jsonResponse({ detail: 'Queued item not found' }, 404);
      }

      if (env.INTAKE_BUFFER_R2 && row.attachments_r2_json) {
        try {
          const refs = JSON.parse(row.attachments_r2_json);
          for (const ref of refs) {
            if (ref.r2_key) {
              await env.INTAKE_BUFFER_R2.delete(ref.r2_key);
            }
          }
        } catch (err) {
          console.log(JSON.stringify({ event: 'r2_cleanup_warn', queue_id: queueId, error: String(err) }));
        }
      }

      await env.DB.prepare(
        "UPDATE edge_intake_queue SET status = 'acked', acked_at = CURRENT_TIMESTAMP WHERE id = ?"
      )
        .bind(queueId)
        .run();

      return jsonResponse({ status: 'acked', queue_id: queueId });
    }

    // POST /notify/email — relay transactional broker notifications via SendGrid (secret stored on Cloudflare)
    if (url.pathname === '/notify/email' && request.method === 'POST') {
      const apiKey = (env.SENDGRID_API_KEY || '').trim();
      if (!apiKey) {
        return jsonResponse(
          { sent: false, detail: 'SENDGRID_API_KEY secret is not configured on this Cloudflare Worker.' },
          503
        );
      }

      let body = {};
      try {
        body = await request.json();
      } catch {
        return jsonResponse({ sent: false, detail: 'Invalid JSON payload' }, 400);
      }

      const toEmail = String(body.to || '').trim();
      const subject = String(body.subject || '').trim();
      const textBody = String(body.text || '');
      const htmlBody = body.html ? String(body.html) : '';
      if (!toEmail || !subject) {
        return jsonResponse({ sent: false, detail: 'Fields "to" and "subject" are required.' }, 400);
      }

      const rawFrom = String(
        body.from || env.NOTIFICATION_FROM_EMAIL || `TwinCover <notifications@${env.INTAKE_EMAIL_DOMAIN || 'twincover.com'}>`
      ).trim();
      const fromMatch = rawFrom.match(/^(.*)<([^>]+)>$/);
      const fromObj = fromMatch
        ? { email: fromMatch[2].trim(), name: fromMatch[1].trim().replace(/^["']|["']$/g, '') || 'TwinCover' }
        : { email: rawFrom, name: 'TwinCover' };

      const content = [{ type: 'text/plain', value: textBody || subject }];
      if (htmlBody) {
        content.push({ type: 'text/html', value: htmlBody });
      }

      const sgPayload = {
        personalizations: [{ to: [{ email: toEmail }] }],
        from: fromObj,
        subject,
        content,
      };

      if (Array.isArray(body.attachments) && body.attachments.length > 0) {
        sgPayload.attachments = body.attachments.map((att) => ({
          content: att.content_base64 || att.content,
          type: att.content_type || 'application/pdf',
          filename: att.filename || 'document.pdf',
          disposition: 'attachment',
        }));
      }

      try {
        const sgResp = await fetch('https://api.sendgrid.com/v3/mail/send', {
          method: 'POST',
          headers: {
            Authorization: `Bearer ${apiKey}`,
            'Content-Type': 'application/json',
          },
          body: JSON.stringify(sgPayload),
        });
        if (sgResp.ok) {
          console.log(JSON.stringify({ event: 'sendgrid_notify_sent', to: toEmail, subject }));
          return jsonResponse({ sent: true, transport: 'cloudflare_sendgrid', status_code: sgResp.status });
        }
        const errText = await sgResp.text().catch(() => '');
        console.log(JSON.stringify({ event: 'sendgrid_notify_error', status: sgResp.status, error: errText.slice(0, 300) }));
        return jsonResponse(
          { sent: false, transport: 'cloudflare_sendgrid', detail: `SendGrid HTTP ${sgResp.status}: ${errText.slice(0, 200)}` },
          502
        );
      } catch (err) {
        return jsonResponse({ sent: false, transport: 'cloudflare_sendgrid', detail: String(err) }, 502);
      }
    }

    return jsonResponse({ detail: 'Not found' }, 404);
  },
};
