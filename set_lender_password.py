import json
from getpass import getpass

from werkzeug.security import generate_password_hash

from app import AUTH_FILE, app


def main():
    if app.config['ENVIRONMENT'] != 'production':
        raise SystemExit('Set LOANBRIDGE_ENV=production before provisioning the lender password.')
    if AUTH_FILE.exists():
        raise SystemExit('A lender password is already configured.')

    password = getpass('New lender password (minimum 12 characters): ')
    confirmation = getpass('Confirm lender password: ')
    if len(password) < 12:
        raise SystemExit('Use a password with at least 12 characters.')
    if len(password) > 1024:
        raise SystemExit('Password is too long.')
    if password != confirmation:
        raise SystemExit('The passwords do not match.')

    try:
        with AUTH_FILE.open('x', encoding='utf-8') as auth_file:
            json.dump({'password_hash': generate_password_hash(password)}, auth_file)
            auth_file.write('\n')
    except FileExistsError:
        raise SystemExit('A lender password is already configured.')

    print('Lender password configured.')


if __name__ == '__main__':
    main()
