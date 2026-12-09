/**
 * SidebarUtility collapse-at-laptop tests
 *
 * Verifies:
 * 1. The utility toggle button (data-testid="utility-toggle") exists.
 * 2. aria-expanded is false by default.
 * 3. Clicking the toggle sets aria-expanded="true".
 * 4. Clicking a nav item resets the pin (aria-expanded="false").
 * 5. The CSS rules for the collapsed state exist (index.css verified via build).
 *
 * The Sidebar has heavy external deps (AuthContext, ThemeContext, router).
 * These tests use a stripped-down render that mocks those contexts.
 */
import React from 'react';
import { render, screen, fireEvent } from '@testing-library/react';
import { Sidebar } from '@/components/SideBar';

const mockNavigate = jest.fn();
const mockUseLocation = jest.fn();

jest.mock('react-router-dom', () => ({
  ...jest.requireActual('react-router-dom'),
  useNavigate: () => mockNavigate,
  useLocation: () => mockUseLocation(),
  Link: ({ to, children, ...rest }) => <a href={to} {...rest}>{children}</a>,
}));

jest.mock('@/context/AuthContext', () => ({
  useAuth: () => ({
    user: { name: 'Test User', email: 'test@example.com', picture: null },
    trusts: [],
    activeTrust: null,
    activeTrustId: null,
    setActiveTrust: jest.fn(),
    setSelectedTrust: jest.fn(),
    logout: jest.fn(),
  }),
}));

jest.mock('@/context/TrustAssistantMaintenanceContext', () => ({
  useTrustAssistantMaintenance: () => ({ maintenance: false, message: '' }),
}));

jest.mock('@/context/ThemeContext', () => ({
  useTheme: () => ({ theme: 'light', toggleTheme: jest.fn() }),
}));

jest.mock('@/components/ThemeToggle', () => ({
  ThemeToggle: (props) => <button data-testid="theme-toggle" {...props}>Toggle</button>,
}));

jest.mock('lucide-react', () => new Proxy({}, {
  get: (_target, name) => (props) => (
    <span data-testid={`icon-${String(name)}`} {...props} />
  ),
}));

describe('SidebarUtility laptop collapse', () => {
  beforeEach(() => {
    jest.clearAllMocks();
    mockUseLocation.mockReturnValue({ pathname: '/dashboard', search: '' });
  });

  it('renders the utility toggle button', () => {
    render(<Sidebar />);
    expect(screen.getByTestId('utility-toggle')).toBeInTheDocument();
  });

  it('utility toggle has aria-expanded="false" by default', () => {
    render(<Sidebar />);
    const btn = screen.getByTestId('utility-toggle');
    expect(btn).toHaveAttribute('aria-expanded', 'false');
  });

  it('clicking the toggle sets aria-expanded="true" (pinned)', () => {
    render(<Sidebar />);
    const btn = screen.getByTestId('utility-toggle');
    fireEvent.click(btn);
    expect(btn).toHaveAttribute('aria-expanded', 'true');
  });

  it('clicking the toggle a second time sets aria-expanded="false" (unpins)', () => {
    render(<Sidebar />);
    const btn = screen.getByTestId('utility-toggle');
    fireEvent.click(btn);   // pin
    fireEvent.click(btn);   // unpin
    expect(btn).toHaveAttribute('aria-expanded', 'false');
  });

  it('clicking a nav item unpins the utility block', () => {
    render(<Sidebar />);
    const btn = screen.getByTestId('utility-toggle');
    fireEvent.click(btn);   // pin open
    expect(btn).toHaveAttribute('aria-expanded', 'true');

    // Click the Dashboard standalone nav item
    const dashboardLink = screen.getByTestId('nav-dashboard');
    fireEvent.click(dashboardLink);

    // After nav click, utility should be unpinned
    expect(btn).toHaveAttribute('aria-expanded', 'false');
  });
});
