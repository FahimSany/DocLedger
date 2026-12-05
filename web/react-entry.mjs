import React, { useEffect, useRef } from 'react';
import { createRoot } from 'react-dom/client';
import { mountWorkspace } from './ui.mjs';

function Workspace() {
  const host = useRef(null);
  useEffect(() => mountWorkspace(host.current), []);
  return React.createElement('div', { ref: host });
}

createRoot(document.getElementById('app')).render(React.createElement(Workspace));
