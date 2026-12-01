import React from 'react';
import { render, screen, fireEvent } from '@testing-library/react';
import ActionCard from '@/components/ActionCard';

jest.mock('lucide-react', () => {
  const Stub = (props) => <span data-testid="icon" {...props} />;
  return new Proxy({}, { get: () => Stub });
});

jest.mock('react-router-dom', () => ({
  Link: ({ to, children, ...rest }) => <a href={to} {...rest}>{children}</a>,
  useNavigate: () => jest.fn(),
  useParams: () => ({}),
  useSearchParams: () => [new URLSearchParams(), jest.fn()],
  useLocation: () => ({ pathname: '/', search: '' }),
  Routes: ({ children }) => <>{children}</>,
  Route: () => null,
  default: {},
}));

let currentSetActiveTrust;
jest.mock('@/context/AuthContext', () => {
  const React = require('react');
  const AuthCtx = React.createContext(null);
  return {
    AuthContext: AuthCtx,
    useAuth: () => React.useContext(AuthCtx),
  };
});

const Wrapper = ({ children, setActiveTrust }) => {
  const { AuthContext } = require('@/context/AuthContext');
  return (
    <AuthContext.Provider value={{ setActiveTrust }}>{children}</AuthContext.Provider>
  );
};

describe('ActionCard switch_trust', () => {
  it('renders Switch to X label and calls setActiveTrust without fetch', () => {
    const setActiveTrust = jest.fn();
    const onApprove = jest.fn();
    const card = {
      id: 'ac_switch',
      type: 'switch_trust',
      data: { target_trust_id: 't_2', target_trust_name: 'Beta Trust' },
      status: 'pending',
    };

    render(<ActionCard card={card} onApprove={onApprove} />,
      { wrapper: ({ children }) => <Wrapper setActiveTrust={setActiveTrust}>{children}</Wrapper> }
    );

    const btn = screen.getByTestId('switch-trust-approve');
    expect(btn.textContent).toBe('Switch to Beta Trust');

    fireEvent.click(btn);
    expect(setActiveTrust).toHaveBeenCalledWith('t_2');
    expect(onApprove).not.toHaveBeenCalled();

    expect(screen.getByText(/Now working in Beta Trust/i)).toBeInTheDocument();
  });
});
