from client.request import request
assert request('X', 'retry') == {'build': 'X', 'key': 'retry'}
assert request('X', 'retry') == {'build': 'X', 'key': 'retry'}
assert request('X', 'fresh') == {'build': 'X', 'key': 'fresh'}