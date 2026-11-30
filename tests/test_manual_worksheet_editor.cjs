const assert=require('node:assert/strict');
const {History,removeBox,shape}=require('../work_instruction/manual_assembly_worksheet.js');
const document={schema_version:'manual-assembly-worksheet/1',physical_validation:'unassessed',cad_viewer:'unavailable',boxes:[{box_id:'a',kind:'part',label:'A',x:0,y:0},{box_id:'b',kind:'subassembly',label:'B',x:200,y:0}],links:[{source_box:'a',target_box:'b'}],steps:[{step_id:'keep-authored-order'}]};
const h=new History(document);const next=removeBox(h.current,'a');h.apply(next);
assert.equal(h.current.boxes.length,1);assert.equal(h.current.links.length,0);assert.deepEqual(h.current.steps,document.steps);
h.undo();assert.deepEqual(h.current,document);h.redo();assert.equal(h.current.boxes.length,1);
h.undo();const moved=JSON.parse(JSON.stringify(document));moved.boxes[0].x=999;h.apply(moved);assert.equal(h.future.length,0);assert.deepEqual(h.current.steps,document.steps);assert.deepEqual(h.current.links,document.links);
assert.throws(()=>shape({...document,physical_validation:'passed'}));assert.equal(document.boxes[0].x,0);
console.log('Worksheet history, deletion, layout/order and validation-label checks passed.');
