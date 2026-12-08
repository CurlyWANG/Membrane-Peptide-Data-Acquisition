// Opt-in integration with the real Notebook importer. All writes go to a disposable library.
// node --experimental-strip-types tests/report_notebook.mjs <Notebook app> <old HTML> <new HTML>
import assert from 'node:assert/strict';
import fs from 'node:fs';
import os from 'node:os';
import path from 'node:path';
import { pathToFileURL } from 'node:url';

const [app, oldFile, newFile] = process.argv.slice(2);
const { Library, refId } = await import(pathToFileURL(path.resolve(app, 'src/core/library.ts')));
const root = fs.mkdtempSync(path.join(os.tmpdir(), 'lda-notebook-import-'));
try {
  const lib = Library.open(root, 'export-test');
  const { experimentId } = lib.importReport(path.resolve(oldFile));
  const project = lib.createProject('Report import regression');
  lib.addExperimentToProject(project.id, experimentId);
  const oldOutputs = Object.values(lib.getExperiment(experimentId).outputs);
  const rawDraftKeys = html => [...html.matchAll(/\bdata-draft="(file\.[^"]+\.note)"/g)].map(m => m[1]);
  const recordingKeys = rawDraftKeys(fs.readFileSync(oldFile, 'utf8'));
  assert.ok(recordingKeys.length > 0);
  const key = recordingKeys[0];
  const target = { kind:'recording', domId:key.slice(5, -5) };
  assert.ok(lib.annotations(experimentId).put(key, { key, field:'text', target, value:'review' }, 0).ok);
  for (const out of oldOutputs) {
    const ref = refId(experimentId, out.saveId, out.index);
    assert.ok(lib.refs(project.id).put(ref, {expId:experimentId, saveId:out.saveId, index:out.index,
      purpose:'original citation', createdAt:new Date().toISOString()}, 0).ok);
  }
  if (oldOutputs.length) {
    const keys = [oldOutputs[0].key];
    lib.updateReportEntries(experimentId, keys, {name:'Reviewed output'});
    lib.updateReportEntries(experimentId, keys, {status:'hidden'});
  }
  assert.equal(lib.importReport(path.resolve(newFile)).experimentId, experimentId);
  const reopened = Library.open(root, 'export-test');
  const exp = reopened.getExperiment(experimentId);
  const newKeys = new Set(rawDraftKeys(fs.readFileSync(reopened.snapshotPath(exp), 'utf8')));
  for (const old of recordingKeys) assert.ok(newKeys.has(old), old);
  assert.deepEqual(reopened.annotations(experimentId).get(key).data.target, target);
  for (const old of oldOutputs) {
    const current = exp.outputs[old.key];
    assert.deepEqual([current.saveId,current.index,current.outputName],[old.saveId,old.index,old.outputName]);
    assert.equal(reopened.refs(project.id).get(refId(experimentId, old.saveId, old.index)).data.purpose,'original citation');
  }
  if (oldOutputs.length) {
    const entryKey = oldOutputs[0].key;
    assert.deepEqual(exp.reportEntries[entryKey], {name:'Reviewed output', status:'hidden'});
    reopened.updateReportEntries(experimentId, [entryKey], {status:'deleted'});
    reopened.updateReportEntries(experimentId, [entryKey], {status:'visible'});
    assert.equal(reopened.getExperiment(experimentId).reportEntries[entryKey].name,'Reviewed output');
  }
  console.log('PASS Notebook import:', recordingKeys.length, 'recording note keys and', oldOutputs.length, 'original output references');
} finally {
  fs.rmSync(root, {recursive:true,force:true});
}
