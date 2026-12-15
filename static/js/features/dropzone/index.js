// The dropzone protocol (docs/adr/0001): the requester creates a dropzone and
// collects from it, the responder submits into it.
export { createDropzone, collectDropzone } from './dropzone.js';
export { submitToDropzone } from './submit.js';

/**
 * @typedef {import('./dropzone.js').CollectStep} CollectStep
 * @typedef {import('./submit.js').SubmitResult} SubmitResult
 */
