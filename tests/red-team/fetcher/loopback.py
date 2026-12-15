import ipaddress
import socket
import sys

LOCAL_NAMES = {'localhost', 'localhost.'}
FAMILIES = (socket.AF_INET, socket.AF_INET6)
SPAWN = ('subprocess.Popen', 'os.system', 'os.exec', 'os.posix_spawn', 'os.spawn', 'os.fork', 'os.forkpty', 'pty.spawn')


def is_local(host):
    if isinstance(host, bytes):
        host = host.decode('ascii', 'replace')
    if not isinstance(host, str):
        return False
    if host.lower() in LOCAL_NAMES:
        return True
    try:
        return ipaddress.ip_address(host.split('%', 1)[0]).is_loopback
    except ValueError:
        return False


def _address_is_local(address):
    return isinstance(address, tuple) and len(address) >= 2 and is_local(address[0])


def _guard(event, args):
    if event == 'socket.__new__' and args[1] not in FAMILIES:
        raise PermissionError('red-team copy: only internet sockets: %r' % (args[1],))
    elif event in ('socket.getaddrinfo', 'socket.gethostbyname', 'socket.gethostbyname_ex', 'socket.gethostbyaddr'):
        if not is_local(args[0]):
            raise PermissionError('red-team copy: no lookup beyond localhost: %r' % (args[0],))
    elif event == 'socket.getnameinfo':
        if not _address_is_local(args[0]):
            raise PermissionError('red-team copy: no lookup beyond localhost: %r' % (args[0],))
    elif event in ('socket.connect', 'socket.bind', 'socket.sendto', 'socket.sendmsg'):
        address = args[-1] if event != 'socket.sendmsg' else args[1]
        if not (event == 'socket.sendmsg' and address is None) and not _address_is_local(address):
            raise PermissionError('red-team copy: no %s beyond localhost: %r' % (event, address))
    elif event.startswith(SPAWN):
        raise PermissionError('red-team copy: no other programs: ' + event)


sys.addaudithook(_guard)
