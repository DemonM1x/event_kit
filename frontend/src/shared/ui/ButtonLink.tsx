import { Link, type LinkProps } from 'react-router';

type Props = LinkProps & { variant?: 'primary' | 'secondary' | 'light' };

export function ButtonLink({ variant = 'primary', className = '', ...props }: Props) {
  return <Link {...props} className={`button button--${variant} ${className}`.trim()} />;
}
