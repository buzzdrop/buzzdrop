// The dropzone protocol (docs/adr/0001): the requester creates a dropzone,
// collects from it or deletes it, the responder submits into it.
export { createDropzone, collectDropzone, deleteDropzone } from './dropzone.js';
export { FORM_BYTES, maxFileBytes, maxNoteBytes, submitToDropzone } from './submit.js';

/**
 * @typedef {import('./dropzone.js').CollectStep} CollectStep
 * @typedef {import('./submit.js').SubmitResult} SubmitResult
 */
