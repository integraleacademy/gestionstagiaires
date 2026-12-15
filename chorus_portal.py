"""Read-only mirror of the issuer's Chorus Pro search, independent from Qonto.

Only the fields needed for reconciliation are retained. The export can include
bank coordinates, which must never reach the database, API responses or logs.
"""
from collections import defaultdict
import csv
from datetime import datetime
from decimal import Decimal
import io
import json
import re
import unicodedata

SIRET = '84089988400026'
MAX_BYTES = 8 * 1024 * 1024
MAX_ROWS = 5000
COLUMNS = {
    'id': 'Identifiant Chorus Pro (Saisir un nombre)', 'number': 'Numéro',
    'status': 'État courant', 'reason': 'Motif de rejet', 'comment': "Commentaire de l'état",
    'type': 'Type facture', 'issued': 'Date Fournisseur', 'deposited': 'Date de dépôt',
    'statusDate': 'Date état courant', 'supplier': 'Fournisseur (identifiant)',
    'siret': 'Destinataire (identifiant)', 'recipient': 'Destinataire (désignation)',
    'total': 'Mt TTC', 'currency': 'Devise de la facture', 'commitment': 'Numéro du bon de commande',
    'service': 'Destinataire (code service)',
}

SCHEMA = """
CREATE TABLE IF NOT EXISTS portal_invoices(
    id TEXT PRIMARY KEY, details TEXT NOT NULL, observed TEXT NOT NULL, active INTEGER NOT NULL
);
CREATE TABLE IF NOT EXISTS portal_changes(
    id TEXT NOT NULL, observed TEXT NOT NULL, status TEXT NOT NULL,
    status_date TEXT NOT NULL, message TEXT NOT NULL, PRIMARY KEY (id, observed)
);
CREATE TABLE IF NOT EXISTS portal_control(
    id INTEGER PRIMARY KEY CHECK(id=1), sealed BLOB, requested INTEGER DEFAULT 0,
    attempt TEXT, job TEXT, error TEXT, success TEXT, source TEXT,
    last_auto TEXT, changes INTEGER DEFAULT 0, skipped INTEGER DEFAULT 0
);
INSERT OR IGNORE INTO portal_control(id) VALUES(1);
"""


class Incomplete(Exception):
    """Reject the entire snapshot if the portal changed its format or scope."""


def folded(value):
    return ''.join(c for c in unicodedata.normalize('NFKD', value.casefold()) if not unicodedata.combining(c))


def category(status):
    name = folded(status)
    if name.startswith(('rejete', 'refuse')):
        return 'rejected'
    if name.startswith(('a recycler', 'suspendu', 'a corriger')):
        return 'action'
    if name.startswith(('mise en paiement', 'payee', 'versee')):
        return 'payment'
    return 'processing'


def parse_export(content, expected=None):
    """Parse the French 'Factures émises' CSV. Never fall back to column positions."""
    if not content or len(content) > MAX_BYTES:
        raise Incomplete
    try:
        table = csv.reader(io.StringIO(content.decode('utf-8-sig'), newline=''), delimiter=';', strict=True)
        header = next(table)
        if any(header.count(label) != 1 for label in COLUMNS.values()):
            raise Incomplete
        fields = {key: header.index(label) for key, label in COLUMNS.items()}
        invoices, seen = [], set()
        for row in table:
            if not row:
                continue
            if len(row) != len(header) or len(seen) >= MAX_ROWS:
                raise Incomplete
            item = {key: ' '.join(row[i].split()) for key, i in fields.items()}
            if (item.pop('supplier') != SIRET or item.pop('type') != 'Facture'
                    or item.pop('currency') not in ('EUR', 'Euro européen', 'Euro')
                    or not re.fullmatch(r'[0-9]{1,24}', item['id']) or item['id'] in seen):
                raise Incomplete
            seen.add(item['id'])
            if folded(item['status']) in ('brouillon', 'supprimee'):
                continue
            if (not all(item[key] for key in ('number', 'status', 'recipient'))
                    or not re.fullmatch(r'[0-9]{14}', item['siret'])
                    or not re.fullmatch(r'[0-9]{1,12}(?:[.,][0-9]{1,2})?', item['total'])
                    or any(len(value) > (4000 if key in ('reason', 'comment') else 300)
                           or '\x00' in value for key, value in item.items())):
                raise Incomplete
            item['total'] = int(Decimal(item['total'].replace(',', '.')) * 100)
            for key in ('issued', 'deposited', 'statusDate'):
                item[key] = datetime.strptime(item[key], '%d/%m/%Y').date().isoformat()
            item['category'] = category(item['status'])
            item['message'] = ' · '.join(dict.fromkeys(filter(None, (item.pop('reason'), item.pop('comment')))))
            invoices.append(item)
        if not invoices or (expected is not None and expected != len(seen)):
            raise Incomplete
        return invoices, len(seen) - len(invoices)
    except (ValueError, StopIteration, csv.Error, IndexError):
        raise Incomplete from None


def publish(db, batch, at, source):
    """Publish in one transaction. Keep the last known status for archived rows."""
    invoices, skipped = batch
    previous = {row['id']: json.loads(row['details']) for row in db.execute('SELECT id,details FROM portal_invoices')}
    changes = 0
    db.execute('UPDATE portal_invoices SET active=0 WHERE active=1')
    for item in invoices:
        key = item['id']
        old = previous.get(key, {})
        if old and (old['number'] != item['number'] or item['statusDate'] < old['statusDate']):
            raise Incomplete
        if any(old.get(k) != item[k] for k in ('status', 'statusDate', 'message')):
            changes += 1
            db.execute('INSERT INTO portal_changes VALUES(?,?,?,?,?)',
                       (key, at, item['status'], item['statusDate'], item['message']))
        db.execute('INSERT OR REPLACE INTO portal_invoices VALUES(?,?,?,1)',
                   (key, json.dumps(item, ensure_ascii=False), at))
    db.execute('''UPDATE portal_control SET success=?, source=?, changes=?, skipped=?,
                  error=NULL, job=NULL WHERE id=1''', (at, source, changes, skipped))


def number(row):
    # Preserve punctuation, suffixes and leading zeroes, including "V2" and "V3".
    return str(row.get('number') or '').strip().casefold()


def compare(local, item):
    if (local.get('state') in ('pending', 'draft', 'cancelled', 'canceled', 'void', 'voided')
            or not (local.get('qontoId') or local.get('document') or local.get('wedof'))):
        return 'Facture non définitive'
    if local.get('total') != item['total']:
        return 'Montant TTC différent'
    if local.get('issued') != item['issued']:
        return 'Date de facture différente ou absente'
    siret = re.sub(r'[.\s-]', '', str(local.get('siret') or ''))
    if siret and siret != item['siret']:
        return 'SIRET différent'
    commitment = str(local.get('commitment') or '').strip()
    if commitment and item['commitment'] and commitment.casefold() != item['commitment'].casefold():
        return 'Engagement différent'
    if not siret and not (commitment and item['commitment']):
        return 'SIRET ou engagement à compléter'
    return ''


def annotate(db, rows):
    """Resolve links from the current register on each read, including after edits.

    The remote date, comment and status are kept distinct from operator entries.
    No new billing line, payment, directory entry or deposit is generated here.
    """
    remote = defaultdict(list)
    local = defaultdict(list)
    for row in rows:
        if number(row):
            local[number(row)].append(row)
    items = []
    for record in db.execute('SELECT * FROM portal_invoices WHERE active=1'):
        item = json.loads(record['details'])
        remote[number(item)].append(item)
        items.append(item)
    for key, group in remote.items():
        matches = local[key]
        if not matches:
            continue
        if len(group) != 1 or len(matches) != 1:
            for record in group + matches:
                record['portalConflict'] = 'Plusieurs factures portent ce numéro'
            continue
        row, item = matches[0], group[0]
        conflict = compare(row, item)
        if conflict:
            row['portalConflict'] = item['portalConflict'] = conflict
            continue
        item['trackingId'] = row['id']
        row['portal'] = item
    return sorted(items, key=lambda x: (x['deposited'], x['id']), reverse=True)


def history(db, key):
    return [dict(status=r['status'], date=r['status_date'], message=r['message'], at=r['observed'])
            for r in db.execute('SELECT * FROM portal_changes WHERE id=? ORDER BY observed DESC', (key,))]
