import React, { useState, useEffect } from 'react';
import Navbar from './components/Navbar';
import SystemHealthModal from './components/SystemHealthModal';
import LandingPage from './pages/LandingPage';
import Login from './pages/Login';
import Register from './pages/Register';
import ClientsList from './pages/ClientsList';
import ClientWorkspace from './pages/ClientWorkspace';
import ProducerCopilot from './pages/ProducerCopilot';
import TemplateEditor from './pages/TemplateEditor';
import AdminDashboard from './pages/AdminDashboard';
import Profile from './pages/Profile';
import PrivacyPolicy from './pages/PrivacyPolicy';
import TermsOfService from './pages/TermsOfService';
import { authApi } from './api/authApi';

const DEFAULT_TITLE = 'TwinCover — Commercial Policy Verification & Producer Copilot';

function getPageFromPathname(pathname) {
  const normalized = (pathname || '/').replace(/\/+$/, '') || '/';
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
  const [activePage, setActivePage] = useState(() => getPageFromPathname(window.location.pathname)); // 'home' | 'copilot' | 'clients' | 'workspace' | 'templates' | 'admin' | 'profile' | 'login' | 'register' | 'privacy' | 'terms'
  const [selectedClientId, setSelectedClientId] = useState(null);
  const [isHealthModalOpen, setIsHealthModalOpen] = useState(false);

  const navigateTo = (page) => {
    setActivePage(page);
    if (page !== 'workspace') {
      setSelectedClientId(null);
    }
    const targetPath = getPathnameForPage(page);
    if (window.location.pathname !== targetPath) {
      window.history.pushState({ page }, '', targetPath);
    }
    window.scrollTo({ top: 0, behavior: 'auto' });
  };

  useEffect(() => {
    if (activePage === 'privacy') {
      document.title = 'Privacy Policy — TwinCover';
    } else if (activePage === 'terms') {
      document.title = 'Terms of Service — TwinCover';
    } else {
      document.title = DEFAULT_TITLE;
    }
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
          <ProducerCopilot initialClientId={selectedClientId} />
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
          <ClientsList onSelectClient={handleOpenClientWorkspace} />
        )}

        {activePage === 'workspace' && isAuthenticated && selectedClientId && (
          <ClientWorkspace
            clientId={selectedClientId}
            onBack={() => {
              setActivePage('clients');
              setSelectedClientId(null);
            }}
          />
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
