import React, { useState, useEffect } from 'react';
import Navbar from './components/Navbar';
import SystemHealthModal from './components/SystemHealthModal';
import LandingPage from './pages/LandingPage';
import Login from './pages/Login';
import Register from './pages/Register';
import ClientsList from './pages/ClientsList';
import ClientWorkspace from './pages/ClientWorkspace';
import ClientEditPage from './pages/ClientEditPage';
import ProducerCopilot from './pages/ProducerCopilot';
import TemplateEditor from './pages/TemplateEditor';
import CarrierLibrary from './pages/CarrierLibrary';
import AdminDashboard from './pages/AdminDashboard';
import Profile from './pages/Profile';
import PrivacyPolicy from './pages/PrivacyPolicy';
import TermsOfService from './pages/TermsOfService';
import ClientSignPage from './pages/ClientSignPage';
import { authApi } from './api/authApi';

const DEFAULT_TITLE = 'TwinCover — Commercial Policy Verification & Producer Copilot';
const DEFAULT_DESCRIPTION =
  'AI-accelerated policy schedule extraction, field verification, client-isolated RAG, and formal letter generation for commercial insurance brokers.';
const ORIGIN = 'https://twincover.com';

const PAGE_META = {
  home: {
    title: DEFAULT_TITLE,
    description: DEFAULT_DESCRIPTION,
    canonical: `${ORIGIN}/`,
    robots: 'index, follow',
  },
  privacy: {
    title: 'Privacy Policy — TwinCover',
    description:
      'Learn how TwinCover collects, uses, stores, and protects commercial insurance brokerage and user identity data.',
    canonical: `${ORIGIN}/privacy`,
    robots: 'index, follow',
  },
  terms: {
    title: 'Terms of Service — TwinCover',
    description:
      'Terms of Service governing access to and use of the TwinCover commercial insurance verification and producer copilot platform.',
    canonical: `${ORIGIN}/terms`,
    robots: 'index, follow',
  },
};

function setMetaTag(selector, attrName, attrValue, content) {
  let el = document.head.querySelector(selector);
  if (!el) {
    el = document.createElement('meta');
    el.setAttribute(attrName, attrValue);
    document.head.appendChild(el);
  }
  el.setAttribute('content', content);
}

function setCanonicalLink(href) {
  let el = document.head.querySelector('link[rel="canonical"]');
  if (!el) {
    el = document.createElement('link');
    el.setAttribute('rel', 'canonical');
    document.head.appendChild(el);
  }
  el.setAttribute('href', href);
}

function getSignTokenFromPathname(pathname) {
  const m = (pathname || '').match(/^\/sign\/([^/]+)\/?$/);
  return m ? decodeURIComponent(m[1]) : null;
}

function getPageFromPathname(pathname) {
  const normalized = (pathname || '/').replace(/\/+$/, '') || '/';
  if (getSignTokenFromPathname(normalized)) return 'public_sign';
  if (normalized === '/privacy' || normalized === '/privacy-policy') return 'privacy';
  if (normalized === '/terms' || normalized === '/terms-of-service') return 'terms';
  return 'home';
}

function getPathnameForPage(page) {
  if (page === 'privacy') return '/privacy';
  if (page === 'terms') return '/terms';
  return '/';
}

export default function App() {
  const [isAuthenticated, setIsAuthenticated] = useState(authApi.isAuthenticated());
  const [currentUser, setCurrentUser] = useState(authApi.getCurrentUser());
  const [activePage, setActivePage] = useState(() => getPageFromPathname(window.location.pathname)); // 'home' | 'copilot' | 'clients' | 'workspace' | 'client_edit' | 'public_sign' | 'templates' | 'admin' | 'profile' | 'login' | 'register' | 'privacy' | 'terms'
  const [publicSignToken, setPublicSignToken] = useState(() => getSignTokenFromPathname(window.location.pathname));
  const [selectedClientId, setSelectedClientId] = useState(null);
  const [editClientReturnPage, setEditClientReturnPage] = useState('clients');
  const [isHealthModalOpen, setIsHealthModalOpen] = useState(false);

  const navigateTo = (page) => {
    setActivePage(page);
    if (page !== 'workspace' && page !== 'client_edit') {
      setSelectedClientId(null);
    }
    const targetPath = getPathnameForPage(page);
    if (window.location.pathname !== targetPath) {
      window.history.pushState({ page }, '', targetPath);
    }
    window.scrollTo({ top: 0, behavior: 'auto' });
  };

  useEffect(() => {
    const meta = PAGE_META[activePage] || {
      title: DEFAULT_TITLE,
      description: DEFAULT_DESCRIPTION,
      canonical: `${ORIGIN}/`,
      robots: 'noindex, nofollow',
    };
    document.title = meta.title;
    setMetaTag('meta[name="description"]', 'name', 'description', meta.description);
    setMetaTag('meta[name="robots"]', 'name', 'robots', meta.robots);
    setMetaTag('meta[property="og:url"]', 'property', 'og:url', meta.canonical);
    setMetaTag('meta[property="og:title"]', 'property', 'og:title', meta.title);
    setMetaTag('meta[property="og:description"]', 'property', 'og:description', meta.description);
    setCanonicalLink(meta.canonical);
  }, [activePage]);

  useEffect(() => {
    setIsAuthenticated(authApi.isAuthenticated());
    setCurrentUser(authApi.getCurrentUser());
    if (window.location.pathname === '/login' || window.location.pathname === '/register') {
      window.history.replaceState(null, '', '/');
    }

    const handlePopState = () => {
      const nextPage = getPageFromPathname(window.location.pathname);
      setActivePage(nextPage);
      setPublicSignToken(getSignTokenFromPathname(window.location.pathname));
      if (nextPage !== 'workspace') {
        setSelectedClientId(null);
      }
    };

    const handleUnauthorized = () => {
      setIsAuthenticated(false);
      setCurrentUser(null);
      navigateTo('login');
    };
    window.addEventListener('popstate', handlePopState);
    window.addEventListener('twincover:unauthorized', handleUnauthorized);
    return () => {
      window.removeEventListener('popstate', handlePopState);
      window.removeEventListener('twincover:unauthorized', handleUnauthorized);
    };
  }, []);

  const handleLoginSuccess = () => {
    setIsAuthenticated(true);
    setCurrentUser(authApi.getCurrentUser());
    navigateTo('copilot');
  };

  const handleLogout = () => {
    authApi.logout();
    window.location.reload();
  };

  const handleOpenClientWorkspace = (clientId) => {
    setSelectedClientId(clientId);
    navigateTo('workspace');
  };

  const handleOpenClientEdit = (clientId, returnPage = 'clients') => {
    setSelectedClientId(clientId);
    setEditClientReturnPage(returnPage);
    navigateTo('client_edit');
  };

  if (activePage === 'public_sign' && publicSignToken) {
    return <ClientSignPage token={publicSignToken} />;
  }

  return (
    <div className="app-container" style={{ display: 'flex', flexDirection: 'column' }}>
      <Navbar
        activePage={activePage}
        setActivePage={navigateTo}
        onOpenHealthModal={() => setIsHealthModalOpen(true)}
        isAuthenticated={isAuthenticated}
        currentUser={currentUser}
        onDemoLoginSuccess={handleLoginSuccess}
      />

      <main className="main-content">
        {activePage === 'home' && (
          <LandingPage
            isAuthenticated={isAuthenticated}
            onLaunchWorkspace={() => navigateTo('copilot')}
            onOpenAuth={(mode) => navigateTo(mode === 'register' ? 'register' : 'login')}
            onDemoLoginSuccess={handleLoginSuccess}
            onNavigate={navigateTo}
          />
        )}

        {activePage === 'privacy' && (
          <PrivacyPolicy
            onBackHome={() => navigateTo('home')}
            onOpenTerms={() => navigateTo('terms')}
          />
        )}

        {activePage === 'terms' && (
          <TermsOfService
            onBackHome={() => navigateTo('home')}
            onOpenPrivacy={() => navigateTo('privacy')}
          />
        )}

        {activePage === 'copilot' && isAuthenticated && (
          <ProducerCopilot
            initialClientId={selectedClientId}
            onEditClient={(clientId) => handleOpenClientEdit(clientId, 'copilot')}
          />
        )}

        {activePage === 'login' && (
          <Login
            onLoginSuccess={handleLoginSuccess}
            onSwitchToRegister={() => navigateTo('register')}
            onNavigate={navigateTo}
          />
        )}

        {activePage === 'register' && (
          <Register
            onRegisterSuccess={handleLoginSuccess}
            onSwitchToLogin={() => navigateTo('login')}
            onNavigate={navigateTo}
          />
        )}

        {activePage === 'clients' && isAuthenticated && (
          <ClientsList
            onSelectClient={handleOpenClientWorkspace}
            onEditClient={(clientId) => handleOpenClientEdit(clientId, 'clients')}
          />
        )}

        {activePage === 'workspace' && isAuthenticated && selectedClientId && (
          <ClientWorkspace
            clientId={selectedClientId}
            onEditClient={(clientId) => handleOpenClientEdit(clientId, 'workspace')}
            onBack={() => {
              setActivePage('clients');
              setSelectedClientId(null);
            }}
          />
        )}

        {activePage === 'client_edit' && isAuthenticated && selectedClientId && (
          <ClientEditPage
            clientId={selectedClientId}
            onOpenWorkspace={handleOpenClientWorkspace}
            onBack={() => {
              if (editClientReturnPage === 'workspace') {
                setActivePage('workspace');
              } else if (editClientReturnPage === 'copilot') {
                setActivePage('copilot');
                setSelectedClientId(null);
              } else {
                setActivePage('clients');
                setSelectedClientId(null);
              }
            }}
          />
        )}

        {activePage === 'markets' && isAuthenticated && (
          <CarrierLibrary onNavigate={navigateTo} />
        )}

        {activePage === 'templates' && isAuthenticated && (
          <TemplateEditor />
        )}

        {activePage === 'admin' && isAuthenticated && (
          <AdminDashboard />
        )}

        {activePage === 'profile' && isAuthenticated && (
          <Profile
            onProfileUpdated={setCurrentUser}
            onLogout={handleLogout}
          />
        )}
      </main>

      <SystemHealthModal
        isOpen={isHealthModalOpen}
        onClose={() => setIsHealthModalOpen(false)}
      />
    </div>
  );
}
