/**
 * Kill log receiver for a Google Sheet.
 *
 * Setup (once):
 *   1. Open the sheet, Extensions > Apps Script, paste this file over Code.gs, save.
 *   2. Deploy > New deployment > type "Web app".
 *      Execute as: Me.  Who has access: Anyone.  Deploy, allow access.
 *   3. Copy the web app URL (ends in /exec) into config.toml as sheet_url.
 *
 * The logger POSTs {"tab": "...", "header": [...], "row": [...]}.
 * Each tool writes to its own tab. A row whose kill_key (column A) is already
 * there is skipped, so retries never make duplicates.
 */
function doPost(e) {
  var lock = LockService.getScriptLock();
  lock.waitLock(20000);
  try {
    var body = JSON.parse(e.postData.contents);
    var name = String(body.tab || 'Logger');
    var ss = SpreadsheetApp.getActiveSpreadsheet();
    var sh = ss.getSheetByName(name);
    if (!sh) {
      sh = ss.insertSheet(name);
    }
    if (sh.getLastRow() === 0) {
      sh.getRange('A:Z').setNumberFormat('@');   // keep times and keys as text
      sh.appendRow(body.header);
      sh.setFrozenRows(1);
    }
    var key = String(body.row[0]);
    var last = sh.getLastRow();
    if (last > 1) {
      var keys = sh.getRange(2, 1, last - 1, 1).getValues();
      for (var i = 0; i < keys.length; i++) {
        if (String(keys[i][0]) === key) {
          return reply({ ok: true, duplicate: true });
        }
      }
    }
    sh.appendRow(body.row);
    return reply({ ok: true });
  } catch (err) {
    return reply({ ok: false, error: String(err) });
  } finally {
    lock.releaseLock();
  }
}

/** The logger's --check calls this to confirm the URL without writing a row. */
function doGet() {
  var ss = SpreadsheetApp.getActiveSpreadsheet();
  return reply({ ok: true, script: 'kill-log', sheet: ss.getName() });
}

function reply(obj) {
  return ContentService.createTextOutput(JSON.stringify(obj)).setMimeType(ContentService.MimeType.JSON);
}
