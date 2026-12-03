import { createRoot } from 'react-dom/client';
import { BrowserRouter } from 'react-router-dom';
import './styles.css';
import './layout.css';
import { App } from './App';

type RootContainer = HTMLElement & { __insuranceRoot?: ReturnType<typeof createRoot> };
const rootContainer = document.getElementById('root') as RootContainer;
rootContainer.__insuranceRoot ??= createRoot(rootContainer);
rootContainer.__insuranceRoot.render(<BrowserRouter><App /></BrowserRouter>);
